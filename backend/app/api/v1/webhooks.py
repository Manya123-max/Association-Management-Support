import hmac
import hashlib
import logging
from collections import deque
from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from typing import Dict, Any, Optional
from app.config import settings
from app.core.auth import get_current_user
from app.core.tenant_context import DEFAULT_TENANT, is_default_tenant, set_current_tenant, system_scope
from app.services.company_service import company_service

logger = logging.getLogger("jira_webhook")
logger.setLevel(logging.INFO)

router = APIRouter(prefix="/webhooks", tags=["Jira Webhooks"])

received_webhooks: deque = deque(maxlen=200)
_ticket_locks: Dict[str, Any] = {}

async def _safe_process_ticket_worker(ticket_key: str):
    import asyncio
    clean_k = ticket_key.upper().strip()
    if clean_k not in _ticket_locks:
        _ticket_locks[clean_k] = asyncio.Lock()
        if len(_ticket_locks) > 1000:
            for k in list(_ticket_locks.keys()):
                if k != clean_k and not _ticket_locks[k].locked():
                    _ticket_locks.pop(k, None)
                    if len(_ticket_locks) <= 1000:
                        break
            else:
                if len(_ticket_locks) > 1000:
                    oldest_k = next(iter(_ticket_locks))
                    if oldest_k != clean_k:
                        _ticket_locks.pop(oldest_k, None)

    lock = _ticket_locks[clean_k]
    if lock.locked():
        logger.info(f"[WebhookWorker] Ticket {clean_k} has an active execution lock. Skipping concurrent trigger.")
        return

    async with lock:
        try:
            from app.services.agents.agent_orchestrator import agent_orchestrator
            from app.core.agent_limits import run_with_limits
            logger.info(f"[WebhookWorker] Acquired execution lock for {clean_k}. Starting agent resolution...")
            await run_with_limits(agent_orchestrator.process_ticket(clean_k), timeout_seconds=120.0, ticket_id=clean_k)
        except Exception as ex:
            logger.error(f"[WebhookWorker] Execution error for ticket {clean_k}: {ex}")


def verify_jira_signature(raw_body: bytes, signature_header: Optional[str]) -> bool:
    """
    Verifies HMAC-SHA256 signature over raw request body using JIRA_WEBHOOK_SECRET.
    Fails closed if secret or signature is missing unless allow_unsigned_webhooks is True.
    """
    if getattr(settings, "allow_unsigned_webhooks", False):
        return True

    secret = getattr(settings, "jira_webhook_secret", "")
    if not secret:
        logger.error("[Jira Webhook Security] JIRA_WEBHOOK_SECRET is empty. Access denied.")
        return False

    if not signature_header:
        return False

    # Extract hex digest (supports format "sha256=abcdef..." or raw hex)
    clean_sig = signature_header.replace("sha256=", "").strip()
    expected_hmac = hmac.new(
        settings.jira_webhook_secret.encode("utf-8"),
        raw_body,
        hashlib.sha256
    ).hexdigest()

    return hmac.compare_digest(expected_hmac.lower(), clean_sig.lower())


def verify_github_signature(raw_body: bytes, signature_header: Optional[str]) -> bool:
    """
    Verifies HMAC-SHA256 signature over raw request body using GITHUB_WEBHOOK_SECRET.
    GitHub supplies this in the X-Hub-Signature-256 header (format: sha256=<hex>).
    Fails closed unless in development with allow_unsigned_webhooks=True.
    """
    if (
        str(getattr(settings, "environment", "")).lower() == "development"
        and getattr(settings, "allow_unsigned_webhooks", False)
    ):
        return True

    secret = getattr(settings, "github_webhook_secret", "")
    if not secret:
        logger.error("[GitHub Webhook Security] GITHUB_WEBHOOK_SECRET is empty. Access denied.")
        return False

    if not signature_header:
        return False

    clean_sig = signature_header.replace("sha256=", "").strip()
    expected_hmac = hmac.new(
        secret.encode("utf-8"),
        raw_body,
        hashlib.sha256
    ).hexdigest()

    return hmac.compare_digest(expected_hmac.lower(), clean_sig.lower())


@router.post("/jira", response_model=Dict[str, Any])
async def handle_jira_webhook(
    request: Request,
    x_hub_signature: Optional[str] = Header(None, alias="X-Hub-Signature"),
    x_atlassian_webhook_signature: Optional[str] = Header(None, alias="X-Atlassian-Webhook-Signature"),
    x_signature: Optional[str] = Header(None, alias="X-Signature")
):
    """
    Jira Webhook Receiver Endpoint.
    Verifies HMAC-SHA256 signature over raw body before parsing or processing.
    """
    # Refuse to process in non-development if secret is empty
    if str(settings.environment).lower() != "development" and not settings.jira_webhook_secret:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Webhook Configuration Error: JIRA_WEBHOOK_SECRET must be configured in non-development environment."
        )

    # This address and its secret come from .env, so it only receives the first company's tickets.
    set_current_tenant(DEFAULT_TENANT)
    raw_body = await request.body()
    sig_header = x_hub_signature or x_atlassian_webhook_signature or x_signature

    if not verify_jira_signature(raw_body, sig_header):
        logger.warning("[Jira Webhook Security] HMAC signature verification failed or signature header missing.")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Unauthorized: Invalid or missing Jira webhook HMAC-SHA256 signature."
        )

    try:
        import json
        body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
        event_name = body.get("webhookEvent", "unknown_event")
        issue = body.get("issue", {})
        issue_key = issue.get("key", "UNKNOWN")
        fields = issue.get("fields", {})

        summary = fields.get("summary", "No summary provided")
        description = fields.get("description", "")
        priority = fields.get("priority", {}).get("name", "Medium")
        status_name = fields.get("status", {}).get("name", "Open")
        issue_type = fields.get("issuetype", {}).get("name", "Task")
        assignee = fields.get("assignee", {}).get("displayName") if fields.get("assignee") else "Unassigned"

        normalized = {
            "id": f"jira-hook-{issue_key}",
            "key": issue_key,
            "title": summary,
            "description": str(description),
            "status": status_name,
            "priority": priority,
            "issue_type": issue_type,
            "assignee": assignee,
            "source": "Jira Cloud Webhook",
            "event_name": event_name,
            "received_at": body.get("timestamp")
        }

        received_webhooks.appendleft(normalized)
        logger.info(f"Successfully verified & processed Jira Webhook event '{event_name}' for ticket {issue_key}")

        labels = fields.get("labels", []) if isinstance(fields.get("labels"), list) else []
        user_info = body.get("user", {}) if isinstance(body.get("user"), dict) else {}
        author = user_info.get("displayName") or user_info.get("name") or user_info.get("emailAddress") or ""
        is_service_account = any(s in author.lower() for s in ["nexus", "bot", "service", "automation"])
        has_auto_label = any(str(l).lower() == "nexus-auto" for l in labels)

        triggered_action = "none"
        if issue_key != "UNKNOWN" and event_name in ["jira:issue_created", "jira:issue_updated"] and has_auto_label and not is_service_account:
            from app.services.job_queue_service import job_queue_service
            enqueue_res = await job_queue_service.enqueue_ticket_resolution(issue_key, task_type="WEBHOOK_INGESTION")
            triggered_action = "queue_enqueued" if not enqueue_res.get("duplicate_suppressed") else "duplicate_suppressed"

        return {
            "status": "success",
            "message": f"Webhook '{event_name}' verified and received for {issue_key}",
            "triggered_action": triggered_action,
            "ticket": normalized
        }
    except Exception as e:
        logger.error(f"Error processing Jira Webhook: {e}")
        raise HTTPException(status_code=400, detail="Invalid webhook JSON payload.")

@router.get("/jira/recent", response_model=Dict[str, Any])
async def get_recent_webhooks(current_user: Dict[str, Any] = Depends(get_current_user)):
    events = list(received_webhooks) if is_default_tenant() else []
    return {
        "total": len(events),
        "events": events[:20]
    }

@router.post("/github", response_model=Dict[str, Any])
async def handle_github_webhook(
    request: Request,
    x_github_event: Optional[str] = Header("ping", alias="X-GitHub-Event"),
    x_hub_signature_256: Optional[str] = Header(None, alias="X-Hub-Signature-256"),
    x_github_delivery: Optional[str] = Header(None, alias="X-GitHub-Delivery")
):
    """
    GitHub App Webhook Receiver Endpoint:
    - Verifies HMAC-SHA256 signature using X-Hub-Signature-256 header.
    - Idempotently deduplicates event deliveries via WebhookDelivery model.
    - Synchronizes installation and repository lifecycle events into multi-tenant tables.
    """
    raw_body = await request.body()
    if not verify_github_signature(raw_body, x_hub_signature_256):
        logger.warning("[GitHub Webhook Security] HMAC-SHA256 signature verification failed.")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Unauthorized: Invalid or missing GitHub webhook HMAC-SHA256 signature."
        )

    import json
    try:
        body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
    except Exception:
        body = {}

    event_name = (x_github_event or body.get("action") or "ping").lower()
    logger.info(f"[GitHub Webhook] Received GitHub App event: '{event_name}', delivery: {x_github_delivery}")

    from app.db.session import AsyncSessionLocal
    from app.models.db_models import WebhookDelivery, GitHubInstallation, GitHubRepository
    from app.services.github_auth_service import github_auth_service
    from sqlalchemy import select

    installation_id = (body.get("installation") or {}).get("id")
    with system_scope():
        async with AsyncSessionLocal() as session:
            owner = (
                await session.execute(
                    select(GitHubInstallation.tenant_id).where(
                        GitHubInstallation.installation_id == int(installation_id or 0)
                    )
                )
            ).scalars().first()
    if installation_id and not owner and len(await company_service.active_ids()) > 1:
        # With several companies, GitHub does not say whose this is. It is linked from the console instead.
        logger.info(f"[GitHub Webhook] Ignored '{event_name}' for unlinked installation {installation_id}.")
        return {"status": "ignored", "reason": "Installation is not linked to a company.", "event": event_name}
    set_current_tenant(owner or DEFAULT_TENANT)

    # Idempotency check using delivery ID
    if x_github_delivery:
        async with AsyncSessionLocal() as session:
            existing = await session.get(WebhookDelivery, x_github_delivery)
            if existing:
                logger.info(f"[GitHub Webhook] Duplicate delivery {x_github_delivery} suppressed.")
                return {
                    "status": "duplicate_suppressed",
                    "delivery_id": x_github_delivery,
                    "event": event_name
                }
            # Record delivery
            new_delivery = WebhookDelivery(
                delivery_id=x_github_delivery,
                event_type=f"github:{event_name}",
                payload=body
            )
            session.add(new_delivery)
            await session.commit()

    if event_name == "ping":
        zen = body.get("zen", "Keep it logically awesome.")
        hook_id = body.get("hook_id")
        return {
            "status": "success",
            "message": "GitHub App webhook pong",
            "zen": zen,
            "hook_id": hook_id
        }

    # Handle installation lifecycle events
    if event_name == "installation":
        action = body.get("action", "")
        inst = body.get("installation", {})
        inst_id = inst.get("id")
        account = inst.get("account", {}).get("login", "unknown")
        account_type = inst.get("account", {}).get("type", "Organization")
        target_type = inst.get("target_type", "Organization")

        async with AsyncSessionLocal() as session:
            if action == "created" and inst_id:
                # Find existing or register under default tenant
                stmt = select(GitHubInstallation).where(GitHubInstallation.installation_id == int(inst_id))
                rec = (await session.execute(stmt)).scalar_one_or_none()
                if rec:
                    rec.is_active = True
                    rec.account_login = account
                    rec.account_type = account_type
                else:
                    rec = GitHubInstallation(
                        tenant_id=DEFAULT_TENANT,
                        installation_id=int(inst_id),
                        account_login=account,
                        account_type=account_type,
                        target_type=target_type,
                        is_active=True,
                        installed_by=body.get("sender", {}).get("login", "github_admin")
                    )
                    session.add(rec)
                await session.commit()

                # Sync any initial repositories sent with installation
                repos_initial = body.get("repositories", [])
                for r in repos_initial:
                    r_full = r.get("full_name")
                    if r_full:
                        r_stmt = select(GitHubRepository).where(
                            GitHubRepository.tenant_id == rec.tenant_id,
                            GitHubRepository.full_name == r_full
                        )
                        existing_repo = (await session.execute(r_stmt)).scalar_one_or_none()
                        if not existing_repo:
                            session.add(GitHubRepository(
                                tenant_id=rec.tenant_id,
                                installation_id=rec.id,
                                github_repo_id=r.get("id", 0),
                                repo_name=r.get("name", r_full.split("/")[-1]),
                                full_name=r_full,
                                is_private=r.get("private", True),
                                default_branch="main"
                            ))
                await session.commit()
                logger.info(f"[GitHub Webhook] Installation {inst_id} created and activated for tenant {rec.tenant_id}")

            elif action in ["deleted", "suspend"] and inst_id:
                stmt = select(GitHubInstallation).where(GitHubInstallation.installation_id == int(inst_id))
                rec = (await session.execute(stmt)).scalar_one_or_none()
                if rec:
                    rec.is_active = False
                    await session.commit()
                    github_auth_service.invalidate_token_cache(rec.tenant_id, rec.installation_id)
                    logger.info(f"[GitHub Webhook] Installation {inst_id} deactivated ({action})")

            elif action == "unsuspend" and inst_id:
                stmt = select(GitHubInstallation).where(GitHubInstallation.installation_id == int(inst_id))
                rec = (await session.execute(stmt)).scalar_one_or_none()
                if rec:
                    rec.is_active = True
                    await session.commit()
                    logger.info(f"[GitHub Webhook] Installation {inst_id} reactivated")

        return {
            "status": "success",
            "message": f"Installation lifecycle '{action}' processed for {account}",
            "installation_id": inst_id
        }

    # Handle installation repository additions and removals
    if event_name == "installation_repositories":
        action = body.get("action", "")
        inst = body.get("installation", {})
        inst_id = inst.get("id")

        async with AsyncSessionLocal() as session:
            stmt = select(GitHubInstallation).where(GitHubInstallation.installation_id == int(inst_id))
            installation = (await session.execute(stmt)).scalar_one_or_none()

            if installation:
                if action == "added":
                    added = body.get("repositories_added", [])
                    for r in added:
                        r_full = r.get("full_name")
                        if r_full:
                            r_stmt = select(GitHubRepository).where(
                                GitHubRepository.tenant_id == installation.tenant_id,
                                GitHubRepository.full_name == r_full
                            )
                            if not (await session.execute(r_stmt)).scalar_one_or_none():
                                session.add(GitHubRepository(
                                    tenant_id=installation.tenant_id,
                                    installation_id=installation.id,
                                    github_repo_id=r.get("id", 0),
                                    repo_name=r.get("name", r_full.split("/")[-1]),
                                    full_name=r_full,
                                    is_private=r.get("private", True),
                                    default_branch="main"
                                ))
                    await session.commit()
                    logger.info(f"[GitHub Webhook] Added {len(added)} repositories to installation {inst_id}")

                elif action == "removed":
                    removed = body.get("repositories_removed", [])
                    for r in removed:
                        r_full = r.get("full_name")
                        if r_full:
                            r_stmt = select(GitHubRepository).where(
                                GitHubRepository.tenant_id == installation.tenant_id,
                                GitHubRepository.full_name == r_full
                            )
                            repo_obj = (await session.execute(r_stmt)).scalar_one_or_none()
                            if repo_obj:
                                await session.delete(repo_obj)
                    await session.commit()
                    logger.info(f"[GitHub Webhook] Removed {len(removed)} repositories from installation {inst_id}")

        return {
            "status": "success",
            "message": f"Repository changes ({action}) processed for installation {inst_id}",
            "installation_id": inst_id
        }

    # Handle pull_request lifecycle events (opened, closed, synchronize) (Phase 6)
    if event_name == "pull_request":
        action = body.get("action", "")
        pr = body.get("pull_request", {})
        pr_number = pr.get("number")
        repo_full = body.get("repository", {}).get("full_name")
        pr_state = pr.get("state")
        merged = pr.get("merged", False)
        final_state = "merged" if merged else pr_state

        if pr_number and repo_full:
            from app.models.db_models import CodeExecutionTask, GitHubRepository
            from app.services.jira_milestone_service import jira_milestone_service
            from datetime import datetime, timezone
            from sqlalchemy.orm.attributes import flag_modified
            async with AsyncSessionLocal() as session:
                stmt = (
                    select(CodeExecutionTask)
                    .join(GitHubRepository, CodeExecutionTask.repository_id == GitHubRepository.id)
                    .where(
                        CodeExecutionTask.pr_number == pr_number,
                        GitHubRepository.full_name == repo_full,
                    )
                )
                task = (await session.execute(stmt)).scalars().first()
                if task:
                    task.pr_status = final_state
                    task.audit_events = list(task.audit_events or []) + [{
                        "event": "WEBHOOK_PR_UPDATED",
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                        "action": action,
                        "state": final_state,
                        "delivery_id": x_github_delivery
                    }]
                    flag_modified(task, "audit_events")
                    await session.commit()
                    logger.info(f"[GitHub Webhook] Updated Task {task.id} with PR #{pr_number} state '{final_state}' ({action})")

                    if action == "closed":
                        try:
                            await jira_milestone_service.sync_milestone(
                                task.ticket_id,
                                "MERGED_OR_REJECTED",
                                {"state": final_state, "pr_number": pr_number}
                            )
                            if merged:
                                await jira_milestone_service.sync_milestone(
                                    task.ticket_id,
                                    "FINAL_RESOLUTION",
                                    {}
                                )
                        except Exception as m_err:
                            logger.warning(f"[GitHub Webhook] Note syncing closed PR milestone: {m_err}")

        return {
            "status": "success",
            "message": f"PR #{pr_number} event '{action}' processed.",
            "delivery_id": x_github_delivery
        }

    # Handle CI check runs and commit status events (Phase 6)
    if event_name in ["check_run", "status"]:
        commit_sha = body.get("commit", {}).get("sha") or body.get("check_run", {}).get("head_sha") or body.get("sha")
        repo_full = body.get("repository", {}).get("full_name")

        if commit_sha:
            from app.models.db_models import CodeExecutionTask, GitHubRepository
            from datetime import datetime, timezone
            from sqlalchemy.orm.attributes import flag_modified
            async with AsyncSessionLocal() as session:
                stmt = select(CodeExecutionTask).where(CodeExecutionTask.commit_sha == commit_sha)
                if repo_full:
                    stmt = (
                        stmt.join(GitHubRepository, CodeExecutionTask.repository_id == GitHubRepository.id)
                        .where(GitHubRepository.full_name == repo_full)
                    )
                task = (await session.execute(stmt)).scalars().first()
                if task:
                    ci_status = dict(task.ci_status or {})
                    ci_status["latest_webhook_event"] = event_name
                    ci_status["state"] = body.get("state") or body.get("check_run", {}).get("conclusion") or "in_progress"
                    task.ci_status = ci_status
                    flag_modified(task, "ci_status")
                    task.audit_events = list(task.audit_events or []) + [{
                        "event": "WEBHOOK_CI_UPDATED",
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                        "event_name": event_name,
                        "delivery_id": x_github_delivery
                    }]
                    flag_modified(task, "audit_events")
                    await session.commit()
                    logger.info(f"[GitHub Webhook] Updated Task {task.id} CI status for commit {commit_sha[:8]}")

        return {
            "status": "success",
            "message": f"CI event '{event_name}' processed.",
            "delivery_id": x_github_delivery
        }

    # Handle code events (push, pull_request)
    return {
        "status": "success",
        "message": f"GitHub event '{event_name}' received.",
        "delivery_id": x_github_delivery
    }
