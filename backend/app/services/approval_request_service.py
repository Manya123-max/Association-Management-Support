"""
Addressed approval requests.

When a plan needs human approval this service works out *who* must approve by asking the
approver directory (which reads the connected Salesforce org and Jira account), records the
request and its recipients in the database, and notifies those people:

  * a Jira comment that @mentions them, so Atlassian emails them through their own settings
  * an in-app notice addressed to each of them

Decisions are verified against the recorded recipients, so nobody can approve by naming
themselves in ticket text, and a requester can never approve their own request.
"""
import hashlib
import logging
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import desc, select

from app.config import settings
from app.db.session import AsyncSessionLocal
from app.models.approver_models import Approver, ApproverDirectory
from app.models.db_models import ApprovalRecipient, ApprovalRequest
from app.services.approval_emails import approval_request_email, decision_email
from app.services.approver_directory_service import approver_directory_service
from app.services.email_service import email_service, on_behalf_of
from app.services.jira_service import jira_service
from app.services.notification_service import notification_service
from app.core.tenant_context import current_tenant, is_default_tenant

logger = logging.getLogger("approval_request_service")

PENDING = "PENDING"
APPROVED = "APPROVED"
REJECTED = "REJECTED"
EXPIRED = "EXPIRED"
NO_APPROVER = "NO_APPROVER_FOUND"
SUPERSEDED = "SUPERSEDED"


class ApprovalRoutingError(Exception):
    """No one in the connected systems can be asked to approve."""


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class ApprovalRequestService:

    # ------------------------------------------------------------------ helpers

    def _select_recipients(self, directory: ApproverDirectory, required_level: int) -> tuple[List[Approver], List[str]]:
        """Everyone at or above the required level who can actually be reached."""
        notes: List[str] = []
        candidates = [a for a in directory.approvers if a.level >= required_level and a.is_contactable]
        if not candidates and required_level > 1:
            candidates = directory.contactable()
            if candidates:
                notes.append(
                    f"No level {required_level} approver with an email address was found in the connected systems, "
                    "so the request was sent to the available administrators instead."
                )
        if not candidates:
            reachable_but_silent = [a for a in directory.approvers if a.level >= required_level]
            if reachable_but_silent:
                notes.append(
                    "Approvers were found but none has an email address that can be used: "
                    + ", ".join(sorted(a.name for a in reachable_but_silent))
                )
        return candidates, notes

    @staticmethod
    def hash_link_token(token: str) -> str:
        """Only the hash is stored, so the database never holds anything that opens a request."""
        return hashlib.sha256((token or "").encode("utf-8")).hexdigest()

    def _console_link(self, issue_key: str) -> str:
        base = (settings.approval_console_base_url or settings.ams_public_url or "").rstrip("/")
        return f"{base}/tickets/{issue_key}" if base else ""

    def _review_link(self, request_id: str, token: Optional[str] = None) -> str:
        base = (settings.approval_console_base_url or settings.ams_public_url or "").rstrip("/")
        if not base:
            return ""
        url = f"{base}/approvals/{request_id}"
        if not token:
            return url
        # Someone opening the link is not signed in, so it has to say which company the request is in.
        company = "" if is_default_tenant() else f"&c={current_tenant()}"
        return f"{url}?t={token}{company}"

    def _comment_body(
        self,
        issue_key: str,
        title: str,
        action_summary: Optional[str],
        risk_notes: List[str],
        recipients: List[Approver],
        routing_notes: List[str],
        expires_at: datetime,
    ) -> str:
        lines = [
            "**Approval needed before anything is changed**",
            "",
            f"**What is being asked for:** {title}",
        ]
        if action_summary:
            lines += ["", f"**What the agent would do:** {action_summary}"]
        if risk_notes:
            lines += ["", "**Why this needs approval:**"] + [f"- {r}" for r in risk_notes]
        lines += [
            "",
            "**Who can approve this:**",
        ]
        for approver in recipients:
            lines.append(f"- {approver.name} ({approver.source_detail or approver.source})")
        link = self._console_link(issue_key)
        if link:
            lines += ["", f"**Review and decide here:** {link}"]
        lines += [
            "",
            f"This request expires on {expires_at.strftime('%d %b %Y at %H:%M UTC')}. "
            "Nothing has been changed in Salesforce and nothing will be until someone above approves.",
        ]
        if routing_notes:
            lines += [""] + [f"_Note: {n}_" for n in routing_notes]
        return "\n".join(lines)

    # ------------------------------------------------------------------ public API

    async def request_approval(
        self,
        issue_key: str,
        plan_hash: str,
        title: str,
        *,
        tenant_id: Optional[str] = None,
        jira_project_key: Optional[str] = None,
        requester_email: Optional[str] = None,
        requester_name: Optional[str] = None,
        action_summary: Optional[str] = None,
        risk_notes: Optional[List[str]] = None,
        required_level: int = 1,
        post_to_jira: bool = True,
    ) -> Dict[str, Any]:
        """
        Resolves approvers from the connected systems, records the request, and notifies them.
        Raises ApprovalRoutingError when nobody can be reached, so the caller can escalate.
        """
        tenant_id = tenant_id or current_tenant()
        clean_key = (issue_key or "").upper().strip()
        project_key = (jira_project_key or clean_key.split("-")[0]).upper()
        risk_notes = list(risk_notes or [])

        directory = await approver_directory_service.resolve(project_key, requester_email=requester_email)
        recipients, routing_notes = self._select_recipients(directory, required_level)
        routing_notes = directory.warnings + routing_notes

        # The requester may never be asked to approve their own request.
        if requester_email:
            low = requester_email.lower()
            before = len(recipients)
            recipients = [r for r in recipients if (r.email or "").lower() != low]
            if len(recipients) < before:
                routing_notes.append("The requester was excluded from the approvers for this request.")

        expires_at = _utc_now() + timedelta(hours=settings.approval_request_expiry_hours)

        async with AsyncSessionLocal() as session:
            # A new plan supersedes any earlier pending request for the same ticket.
            stmt = select(ApprovalRequest).where(
                ApprovalRequest.ticket_id == clean_key,
                ApprovalRequest.tenant_id == tenant_id,
                ApprovalRequest.status == PENDING,
            )
            for stale in (await session.execute(stmt)).scalars().all():
                if stale.plan_hash != plan_hash:
                    stale.status = SUPERSEDED
                    stale.audit_events = (stale.audit_events or []) + [
                        {"event": "SUPERSEDED", "at": _utc_now().isoformat(), "by_plan_hash": plan_hash}
                    ]

            request = ApprovalRequest(
                tenant_id=tenant_id,
                ticket_id=clean_key,
                jira_project_key=project_key,
                plan_hash=plan_hash,
                requested_by=requester_email,
                title=title[:500],
                action_summary=action_summary,
                risk_notes=risk_notes,
                required_level=required_level,
                connection_fingerprint=directory.identity.fingerprint,
                status=PENDING if recipients else NO_APPROVER,
                expires_at=expires_at,
                audit_events=[{
                    "event": "APPROVAL_REQUESTED",
                    "at": _utc_now().isoformat(),
                    "required_level": required_level,
                    "resolved_from": {
                        "salesforce_org_id": directory.identity.salesforce_org_id,
                        "jira_site": directory.identity.jira_site,
                    },
                    "routing_notes": routing_notes,
                }],
            )
            session.add(request)
            await session.flush()

            link_expiry = min(expires_at, _utc_now() + timedelta(hours=settings.approval_link_ttl_hours))
            link_tokens: Dict[str, str] = {}
            for approver in recipients:
                token = secrets.token_urlsafe(32)
                link_tokens[(approver.email or "").lower()] = token
                session.add(ApprovalRecipient(
                    request_id=request.id,
                    name=approver.name,
                    email=approver.email,
                    level=approver.level,
                    source=approver.source,
                    source_detail=approver.source_detail,
                    jira_account_id=approver.jira_account_id,
                    salesforce_user_id=approver.salesforce_user_id,
                    channels={},
                    link_token_hash=self.hash_link_token(token),
                    link_token_expires_at=link_expiry,
                ))
            await session.commit()
            request_id = request.id

        if not recipients:
            message = (
                f"No one could be found to approve {clean_key} in the connected Salesforce org "
                f"({directory.identity.salesforce_org_id or 'not connected'}) or Jira project {project_key}."
            )
            logger.error(f"[ApprovalRequest] {message} Notes: {routing_notes}")
            raise ApprovalRoutingError(message)

        delivery = await self._notify(
            request_id=request_id,
            issue_key=clean_key,
            title=title,
            action_summary=action_summary,
            risk_notes=risk_notes,
            recipients=recipients,
            routing_notes=routing_notes,
            expires_at=expires_at,
            post_to_jira=post_to_jira,
            link_tokens=link_tokens,
            requester_email=requester_email,
            requester_name=requester_name,
        )

        return {
            "request_id": request_id,
            "status": PENDING,
            "ticket_id": clean_key,
            "plan_hash": plan_hash,
            "required_level": required_level,
            "approvers": [
                {"name": a.name, "email": a.email, "level": a.level, "source": a.source, "source_detail": a.source_detail}
                for a in recipients
            ],
            "resolved_from": {
                "salesforce_org_id": directory.identity.salesforce_org_id,
                "jira_site": directory.identity.jira_site,
                "fingerprint": directory.identity.fingerprint,
            },
            "routing_notes": routing_notes,
            "delivery": delivery,
            "expires_at": expires_at.isoformat(),
        }

    async def _notify(
        self,
        *,
        request_id: str,
        issue_key: str,
        title: str,
        action_summary: Optional[str],
        risk_notes: List[str],
        recipients: List[Approver],
        routing_notes: List[str],
        expires_at: datetime,
        post_to_jira: bool,
        link_tokens: Optional[Dict[str, str]] = None,
        requester_email: Optional[str] = None,
        requester_name: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Notifies every recipient. A channel that fails is recorded, never raised."""
        delivery: Dict[str, Any] = {"jira_comment": "skipped", "in_app": 0, "email": 0, "errors": []}
        link_tokens = link_tokens or {}

        if post_to_jira:
            try:
                body = self._comment_body(issue_key, title, action_summary, risk_notes, recipients, routing_notes, expires_at)
                await jira_service.add_comment_with_mentions(
                    issue_key, body, [a.jira_account_id for a in recipients if a.jira_account_id]
                )
                delivery["jira_comment"] = "sent"
            except Exception as e:
                delivery["jira_comment"] = "failed"
                delivery["errors"].append(f"Jira comment: {e}")
                logger.warning(f"[ApprovalRequest] Jira notification failed for {issue_key}: {e}")

        link = self._console_link(issue_key)
        for approver in recipients:
            # Email: each approver gets their own link, so a forwarded message cannot be used
            # by someone the request was never addressed to.
            try:
                token = link_tokens.get((approver.email or "").lower())
                review_url = self._review_link(request_id, token) or link
                message = approval_request_email(
                    approver_name=approver.name,
                    ticket_id=issue_key,
                    title=title,
                    action_summary=action_summary,
                    risk_notes=risk_notes,
                    requested_by=requester_email,
                    review_url=review_url,
                    expires_at=expires_at,
                )
                queued = await email_service.queue(
                    to_email=approver.email,
                    to_name=approver.name,
                    # Sent on behalf of whoever needs the change, so the approver can see who
                    # it is for and reply straight to them.
                    from_name=on_behalf_of(requester_name, requester_email),
                    reply_to=requester_email,
                    subject=message["subject"],
                    body_text=message["text"],
                    body_html=message["html"],
                    purpose="approval_request",
                    related_type="approval_request",
                    related_id=request_id,
                    dedupe_key=f"approval_request:{request_id}:{(approver.email or '').lower()}",
                )
                if queued.get("queued"):
                    delivery["email"] += 1
            except Exception as e:
                delivery["errors"].append(f"Email for {approver.name}: {e}")

            try:
                notification_service.add_notification(
                    ticket_id=issue_key,
                    notif_type="approval-required",
                    title=f"Your approval is needed: {title}"[:200],
                    message=(
                        f"{issue_key} is waiting for your approval. "
                        f"{action_summary or 'Review the plan before anything is changed.'} "
                        "Nothing has been changed yet."
                    ),
                    severity="warning",
                    operational_priority="P1",
                    effort_level="Low",
                    security_risk="Approval Gated",
                    summary=title,
                    recipient_email=approver.email,
                    recipient_name=approver.name,
                    action_url=link or None,
                )
                delivery["in_app"] += 1
            except Exception as e:
                delivery["errors"].append(f"In-app notice for {approver.name}: {e}")

        try:
            async with AsyncSessionLocal() as session:
                stmt = select(ApprovalRecipient).where(ApprovalRecipient.request_id == request_id)
                for row in (await session.execute(stmt)).scalars().all():
                    row.channels = {"jira_comment": delivery["jira_comment"], "in_app": "sent"}
                    row.notified_at = _utc_now()
                await session.commit()
        except Exception as e:
            logger.warning(f"[ApprovalRequest] Could not record delivery for {request_id}: {e}")

        return delivery

    async def _assert_still_authorised(
        self, approver_email: str, project_key: Optional[str], requester_email: Optional[str]
    ) -> None:
        """
        Confirms the approver is still an approver in the connected systems.

        If those systems cannot be read right now, the recorded recipient list stands: it was
        itself derived from the org when the request was raised, so falling back to it keeps
        approvals working during an outage instead of blocking every change.
        """
        try:
            directory = await approver_directory_service.resolve(project_key, requester_email=requester_email)
        except Exception as e:
            logger.warning(f"[ApprovalRequest] Could not re-check approver authority ({e}); using the recorded recipients.")
            return
        if not directory.approvers:
            logger.warning("[ApprovalRequest] The connected systems returned no approvers; using the recorded recipients.")
            return
        if not any((a.email or "").lower() == approver_email for a in directory.approvers):
            raise PermissionError(
                "Your access to approve this has been removed in the connected Salesforce org or Jira project."
            )

    async def list_pending_for(self, email: str, tenant_id: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
        """Requests awaiting a decision from this person."""
        tenant_id = tenant_id or current_tenant()
        low = (email or "").lower()
        if not low:
            return []
        async with AsyncSessionLocal() as session:
            stmt = (
                select(ApprovalRequest)
                .join(ApprovalRecipient, ApprovalRecipient.request_id == ApprovalRequest.id)
                .where(
                    ApprovalRequest.tenant_id == tenant_id,
                    ApprovalRequest.status == PENDING,
                    ApprovalRecipient.email.isnot(None),
                )
                .order_by(desc(ApprovalRequest.created_at))
                .limit(limit)
            )
            rows = (await session.execute(stmt)).scalars().unique().all()
            out = []
            for req in rows:
                if not any((r.email or "").lower() == low for r in req.recipients):
                    continue
                expired = req.expires_at is not None and req.expires_at < _utc_now()
                out.append({
                    "request_id": req.id,
                    "ticket_id": req.ticket_id,
                    "title": req.title,
                    "action_summary": req.action_summary,
                    "risk_notes": req.risk_notes or [],
                    "requested_by": req.requested_by,
                    "required_level": req.required_level,
                    "status": EXPIRED if expired else req.status,
                    "expires_at": req.expires_at.isoformat() if req.expires_at else None,
                    "created_at": req.created_at.isoformat() if req.created_at else None,
                })
            return out

    async def record_decision(
        self,
        request_id: str,
        decision: str,
        approver_email: str,
        *,
        tenant_id: Optional[str] = None,
        comments: Optional[str] = None,
        expected_plan_hash: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Records an approve/reject from a verified recipient. The identity must come from the
        signed-in user, never from a request body field the caller chose.
        """
        tenant_id = tenant_id or current_tenant()
        choice = (decision or "").strip().upper()
        if choice not in (APPROVED, REJECTED):
            raise ValueError("Decision must be APPROVED or REJECTED.")
        low = (approver_email or "").lower()
        if not low:
            raise PermissionError("An authenticated approver identity is required.")

        async with AsyncSessionLocal() as session:
            request = await session.get(ApprovalRequest, request_id)
            if not request or request.tenant_id != tenant_id:
                raise ValueError(f"Approval request '{request_id}' was not found.")
            if request.status != PENDING:
                raise ValueError(f"This request is already {request.status.lower()}.")
            if request.expires_at and request.expires_at < _utc_now():
                request.status = EXPIRED
                await session.commit()
                raise ValueError("This approval request has expired. Run the ticket again to raise a new one.")
            if expected_plan_hash and expected_plan_hash != request.plan_hash:
                raise ValueError("The plan has changed since this request was sent. A new approval is required.")
            if (request.requested_by or "").lower() == low:
                raise PermissionError("You cannot approve your own request.")
            if not any((r.email or "").lower() == low for r in request.recipients):
                raise PermissionError("You are not one of the approvers for this request.")

            # Re-check against the org at the moment of the decision: someone may have been
            # deactivated or had their access removed since the request was raised.
            await self._assert_still_authorised(low, request.jira_project_key, request.requested_by)

            request.status = choice
            request.decided_by = approver_email
            request.decision_comments = comments
            request.decided_at = _utc_now()
            request.audit_events = (request.audit_events or []) + [
                {"event": choice, "at": request.decided_at.isoformat(), "by": approver_email, "comments": comments}
            ]
            result = {
                "request_id": request.id,
                "ticket_id": request.ticket_id,
                "plan_hash": request.plan_hash,
                "status": choice,
                "decided_by": approver_email,
                "title": request.title,
                "requested_by": request.requested_by,
            }
            await session.commit()

        await self._tell_requester(result, comments)
        return result

    async def _tell_requester(self, result: Dict[str, Any], comments: Optional[str]) -> None:
        """Closes the loop for whoever raised the request. Never raises."""
        requester = result.get("requested_by")
        if not requester:
            return
        try:
            message = decision_email(
                requester_name=requester.split("@")[0].replace(".", " ").title(),
                ticket_id=result["ticket_id"],
                title=result.get("title") or result["ticket_id"],
                decision=result["status"],
                decided_by=result["decided_by"],
                comments=comments,
                ticket_url=self._console_link(result["ticket_id"]),
            )
            await email_service.queue(
                to_email=requester,
                from_name=on_behalf_of(None, result["decided_by"]),
                reply_to=result["decided_by"],
                subject=message["subject"],
                body_text=message["text"],
                body_html=message["html"],
                purpose="approval_decision",
                related_type="approval_request",
                related_id=result["request_id"],
                dedupe_key=f"approval_decision:{result['request_id']}",
            )
            notification_service.add_notification(
                ticket_id=result["ticket_id"],
                notif_type="approved" if result["status"] == APPROVED else "rejected",
                title=f"Your request on {result['ticket_id']} was "
                      f"{'approved' if result['status'] == APPROVED else 'not approved'}",
                message=f"{result['decided_by']} {'approved' if result['status'] == APPROVED else 'rejected'} "
                        f"your request." + (f" Their note: {comments}" if comments else ""),
                severity="success" if result["status"] == APPROVED else "warning",
                summary=result.get("title"),
                recipient_email=requester,
            )
        except Exception as e:
            logger.warning(f"[ApprovalRequest] Could not tell the requester about {result['request_id']}: {e}")


approval_request_service = ApprovalRequestService()
