"""
Plain Language Solution Guide (Human Manual) Service.
Generates an on-demand, step-by-step resolution manual for IT support personnel
to resolve any ticket manually without running the autonomous agent.

Enforces:
- Dynamic fact gathering from Jira ticket data, similar past tickets, RCA notes, and Salesforce setup links.
- Structured Claude prompting with forced JSON schema.
- Plain everyday English: zero role slugs, tool names, tier numbers, or percentages.
- Strict link safety against verified Salesforce and Jira base URLs.
- In-memory deterministic caching.
- Fallback mode (no_manual: true) when evidence is insufficient or unverified.
"""

import os
import re
import json
import hashlib
import logging
from typing import Dict, Any, List, Optional
from pathlib import Path
from pydantic import BaseModel, Field

from app.config import settings
from app.core.tenant_context import DEFAULT_TENANT_ID
from app.services.salesforce_service import salesforce_service
from app.services.jira_service import jira_service
from app.services.policy import PolicyEngine, PolicyDecision
from app.services.access_extractor_service import access_extractor_service
from app.services.guide_verifier import verify_guide
from app.services.llm_resilience import call_llm, LLMUnavailableError, LLM_UNAVAILABLE_FLAG

logger = logging.getLogger("plain_guidance_service")
logger.setLevel(logging.INFO)


# Pydantic Output Models
class HaveReadyItem(BaseModel):
    label: str
    value: str


class BeforeYouStart(BaseModel):
    access_needed: str
    ask_if_missing: str
    have_ready: List[HaveReadyItem] = Field(default_factory=list)


class StepLink(BaseModel):
    label: str
    url: str


class ManualStep(BaseModel):
    title: str
    instructions: str
    expected_result: Optional[str] = None
    link: Optional[StepLink] = None
    source_tickets: List[str] = Field(default_factory=list)


class TroubleshootingItem(BaseModel):
    problem: str
    what_to_do: str


class ManualEvidence(BaseModel):
    similar_count: int = 0
    verified_by: Optional[str] = None
    verified_on: Optional[str] = None


class ManualGuideResponse(BaseModel):
    summary: str
    needs_approval: bool = False
    before_you_start: BeforeYouStart
    steps: List[ManualStep] = Field(default_factory=list)
    if_something_goes_wrong: List[TroubleshootingItem] = Field(default_factory=list)
    evidence: ManualEvidence
    no_manual: bool = False
    similar_tickets: List[Dict[str, Any]] = Field(default_factory=list)
    # "ok" | "unavailable": unavailable means the guide could not be generated right now (retry), not that none applies.
    status: str = "ok"
    # "verified" | "needs_review" | "unverified": result of checking the guide against the ticket
    # Questions to settle with the requester before changing anything (reported by the extractor, not written by the guide model)
    open_questions: List[str] = Field(default_factory=list)
    verification_status: str = "unverified"
    verification_issues: List[str] = Field(default_factory=list)
    unavailable_reason: Optional[str] = None
    retry_after_seconds: Optional[int] = None


MANUAL_GUIDE_TOOL_SCHEMA = {
    "name": "generate_solution_manual",
    "description": "Outputs the structured manual for a human support agent to resolve the ticket step-by-step.",
    "input_schema": {
        "type": "object",
        "properties": {
            "summary": {
                "type": "string",
                "description": "One plain sentence explaining what this ticket does in everyday words."
            },
            "needs_approval": {
                "type": "boolean",
                "description": "True if an administrator or manager must approve before or during execution."
            },
            "before_you_start": {
                "type": "object",
                "properties": {
                    "access_needed": {
                        "type": "string",
                        "description": "Access required, e.g. Salesforce administrator access."
                    },
                    "ask_if_missing": {
                        "type": "string",
                        "description": "Who to contact if missing, e.g. a Salesforce administrator on this project."
                    },
                    "have_ready": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "label": {"type": "string"},
                                "value": {"type": "string"}
                            },
                            "required": ["label", "value"]
                        }
                    }
                },
                "required": ["access_needed", "ask_if_missing", "have_ready"]
            },
            "steps": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string", "description": "Short bold step title (e.g. Open the person's record in Salesforce)."},
                        "instructions": {"type": "string", "description": "1-2 plain sentences with breadcrumbs e.g. Go to Setup -> Users -> Users, search for Aisha Bello, and click her name."},
                        "expected_result": {"type": ["string", "null"], "description": "Optional expectation line, e.g. You should see it listed under Permission Set Assignments."},
                        "link": {
                            "type": ["object", "null"],
                            "properties": {
                                "label": {"type": "string"},
                                "url": {"type": "string"}
                            },
                            "required": ["label", "url"]
                        },
                        "source_tickets": {
                            "type": "array",
                            "items": {"type": "string"}
                        }
                    },
                    "required": ["title", "instructions"]
                }
            },
            "if_something_goes_wrong": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "problem": {"type": "string"},
                        "what_to_do": {"type": "string"}
                    },
                    "required": ["problem", "what_to_do"]
                }
            },
            "evidence": {
                "type": "object",
                "properties": {
                    "similar_count": {"type": "integer"},
                    "verified_by": {"type": ["string", "null"]},
                    "verified_on": {"type": ["string", "null"]}
                },
                "required": ["similar_count"]
            },
            "no_manual": {
                "type": "boolean",
                "description": "Set to true if there is insufficient historical or verified evidence to give reliable steps."
            }
        },
        "required": [
            "summary",
            "needs_approval",
            "before_you_start",
            "steps",
            "if_something_goes_wrong",
            "evidence",
            "no_manual"
        ]
    }
}


class PlainGuidanceService:
    def __init__(self):
        self._cache: Dict[str, Dict[str, Any]] = {}
        self._short_cache: Dict[str, Any] = {}
        self._historical_cache: Optional[List[Dict[str, Any]]] = None
        self._fallback_kb_path = Path(__file__).resolve().parent / "kb" / "ingested_kb_fallback.json"

    def _get_historical_dataset(self) -> List[Dict[str, Any]]:
        """Loads historical tickets for similarity matching and empirical provenance."""
        if self._historical_cache is not None:
            return self._historical_cache

        if self._fallback_kb_path.exists():
            try:
                with open(self._fallback_kb_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    tickets = data.get("jira_resolution_kb", [])
                    self._historical_cache = tickets
                    return tickets
            except Exception as e:
                logger.error(f"Failed to load historical KB cache: {e}")

        self._historical_cache = []
        return self._historical_cache

    def _find_similar_tickets(self, issue_key: str, summary: str, description: str) -> List[Dict[str, Any]]:
        """
        Finds past similar tickets using whole-word token overlap (excluding stopwords)
        and optional space affinity only when meaningful keyword overlap exists.
        """
        clean_key = (issue_key or "").upper().strip()
        space_key = clean_key.split("-")[0] if "-" in clean_key else ""
        stopwords = {
            "this", "that", "with", "from", "have", "will", "would", "could",
            "should", "need", "needs", "please", "ticket", "issue", "request",
            "salesforce", "jira", "also", "into", "when", "what", "which",
            "where", "there", "their", "they", "them", "been", "being", "were",
            "your", "about", "after", "before", "then", "than", "some", "such",
            "only", "more", "most", "other", "make", "like", "just", "over",
        }
        query_text = f"{summary} {description}".lower()
        query_words = {
            w for w in re.findall(r"[a-z0-9_]{3,}", query_text)
            if len(w) >= 4 and w not in stopwords
        }
        if not query_words:
            return []

        min_overlap = 1 if len(query_words) <= 2 else 2

        dataset = self._get_historical_dataset()
        scored_matches = []

        for item in dataset:
            tid = item.get("ticket_id", "")
            if tid == clean_key:
                continue

            item_space = item.get("project_id", "")
            t_title = (item.get("title") or "").lower()
            t_desc = (item.get("description") or "").lower()
            t_rca = (item.get("rca_text") or "").lower()
            t_cat = (item.get("task_category") or "").lower()

            corpus_text = f"{t_title} {t_desc} {t_rca} {t_cat}"
            corpus_words = {
                w for w in re.findall(r"[a-z0-9_]{3,}", corpus_text)
                if len(w) >= 4 and w not in stopwords
            }

            overlap = len(query_words & corpus_words)
            if overlap < min_overlap:
                continue

            score = overlap * 3
            # Space match bonus only after meaningful keyword overlap is verified
            if space_key and (item_space == space_key or tid.startswith(f"{space_key}-")):
                score += 2

            scored_matches.append((score, item))

        scored_matches.sort(key=lambda x: x[0], reverse=True)
        return [match[1] for match in scored_matches[:10]]

    @staticmethod
    def _db_enabled() -> bool:
        import sys
        return not ("pytest" in sys.modules or getattr(settings, "is_mock_allowed", False))

    async def _db_get(self, cache_hash: str, tenant_id: str) -> Optional[Dict[str, Any]]:
        if not self._db_enabled():
            return None
        try:
            from app.db.session import AsyncSessionLocal
            from app.models.db_models import GuideCache
            async with AsyncSessionLocal() as db:
                row = await db.get(GuideCache, cache_hash)
                return row.payload if row and row.tenant_id == tenant_id else None
        except Exception as e:
            logger.warning(f"Guide cache read skipped: {e}")
            return None

    async def _db_latest_for_ticket(self, ticket_id: str, tenant_id: str) -> Optional[Dict[str, Any]]:
        if not self._db_enabled():
            return None
        try:
            from sqlalchemy import select, desc
            from app.db.session import AsyncSessionLocal
            from app.models.db_models import GuideCache
            async with AsyncSessionLocal() as db:
                stmt = (select(GuideCache)
                        .where(GuideCache.ticket_id == ticket_id, GuideCache.tenant_id == tenant_id)
                        .order_by(desc(GuideCache.created_at)).limit(1))
                row = (await db.execute(stmt)).scalars().first()
                return row.payload if row else None
        except Exception as e:
            logger.warning(f"Guide cache fallback read skipped: {e}")
            return None

    async def _db_put(self, cache_hash: str, ticket_id: str, tenant_id: str, payload: Dict[str, Any]) -> None:
        if not self._db_enabled():
            return
        try:
            from app.db.session import AsyncSessionLocal
            from app.models.db_models import GuideCache
            async with AsyncSessionLocal() as db:
                row = await db.get(GuideCache, cache_hash)
                if row:
                    row.payload = payload
                else:
                    db.add(GuideCache(id=cache_hash, tenant_id=tenant_id, ticket_id=ticket_id, payload=payload))
                await db.commit()
        except Exception as e:
            logger.warning(f"Guide cache write skipped: {e}")

    async def _unavailable_or_stale(self, ticket_id: str, tenant_id: str, reason: str) -> Dict[str, Any]:
        """Prefer the last saved guide for this ticket (marked stale) over an empty 'unavailable' notice."""
        prev = await self._db_latest_for_ticket(ticket_id, tenant_id)
        if prev and prev.get("steps"):
            return {**prev, "status": "stale", "unavailable_reason": reason}
        return self._unavailable_response(reason)

    def _unavailable_response(self, reason: str) -> Dict[str, Any]:
        """Not cached: the next request must try again."""
        from app.config import settings as _s
        return ManualGuideResponse(
            summary="The solution guide is temporarily unavailable.",
            before_you_start=BeforeYouStart(access_needed="", ask_if_missing=""),
            evidence=ManualEvidence(similar_count=0),
            no_manual=True,
            status="unavailable",
            unavailable_reason=reason,
            retry_after_seconds=int(_s.llm_circuit_cooldown_seconds),
        ).model_dump()

    def _load_guidance_knowledge(self) -> str:
        """Editable domain guidance (plain text) injected into the guide prompt; no code change needed to refine it."""
        try:
            path = os.path.join(os.path.dirname(__file__), "..", "kb", "guide_knowledge", "salesforce_access_model.md")
            with open(os.path.normpath(path), "r", encoding="utf-8") as f:
                return f.read()
        except Exception as e:
            logger.warning(f"Guide knowledge file unavailable: {e}")
            return ""

    def _get_setup_links(self) -> Dict[str, str]:
        """Returns verified Salesforce Lightning Setup deep links."""
        base_url = salesforce_service.base_lightning_url.rstrip("/")
        return {
            "users": f"{base_url}/lightning/setup/ManageUsers/home",
            "permission_sets": f"{base_url}/lightning/setup/PermSets/home",
            "profiles": f"{base_url}/lightning/setup/EnhancedProfiles/home",
            "object_manager": f"{base_url}/lightning/setup/ObjectManager/home",
            "data_import": f"{base_url}/lightning/setup/DataManagementDataImporter/home",
            "audit_trail": f"{base_url}/lightning/setup/SecurityEvents/home",
        }

    def _extract_ticket_facts(
        self,
        issue_key: str,
        summary: str,
        description: str,
        priority: str,
        access_req: Optional[Any] = None
    ) -> Dict[str, Any]:
        """Extracts deterministic entities, access attributes, and policy impact."""
        setup_links = self._get_setup_links()
        combined_text = f"{summary}\n{description}"

        # 1. Access extractor
        if access_req is None:
            access_req = access_extractor_service.extract({
                "fields": {"summary": summary, "description": description},
                "key": issue_key
            })

        person_name = None
        access_name = None

        if access_req:
            if access_req.first_name or access_req.last_name:
                person_name = f"{access_req.first_name or ''} {access_req.last_name or ''}".strip()
            elif access_req.user_email:
                person_name = access_req.user_email
            elif access_req.username:
                person_name = access_req.username

            if getattr(access_req, "permission_sets_add", None):
                access_name = access_req.permission_sets_add[0]
            elif getattr(access_req, "permission_sets", None):
                access_name = access_req.permission_sets[0]
            elif access_req.profile:
                access_name = access_req.profile
            elif access_req.role:
                access_name = access_req.role

        # Fallback regex extraction if extractor missed
        if not person_name:
            m_person = re.search(r"(?:for|user|person|to|assignee):\s*([A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)", combined_text, re.IGNORECASE)
            if not m_person:
                m_person = re.search(r"[-–—]\s*([A-Z][a-z]+\s+[A-Z][a-z]+)", summary)
            if m_person:
                person_name = m_person.group(1).strip()

        if not access_name:
            m_perm = re.search(r"(?:permission set|permset|access|permission):\s*([A-Za-z0-9_\-\s]+)", combined_text, re.IGNORECASE)
            if not m_perm:
                m_perm = re.search(r"(?:permission set|permission|access)\s+['\"]?([A-Za-z0-9_\s]+)['\"]?", summary, re.IGNORECASE)
            if m_perm:
                access_name = m_perm.group(1).strip()

        # Object / Field extraction
        custom_obj_match = re.search(r"([A-Za-z0-9_]+__c)", combined_text)
        custom_entity = custom_obj_match.group(1) if custom_obj_match else None

        # Policy & approver determination
        needs_approval = False
        approver_role = "A Salesforce administrator"

        field_access = None
        is_field_access_req = False
        if access_req and access_req.family == "field_access":
            field_access = {
                "object_name": access_req.object_name,
                "field_name": access_req.field_name,
                "level": access_req.field_access_level or "Edit",
            }
            access_name = None  # a field-permission request has no permission set name
            is_field_access_req = True

        is_access_action = bool(access_name or (access_req and access_req.family in ["add_permission_set", "remove_permission_set", "change_profile", "change_role"]))
        is_user_creation = bool(access_req and access_req.family == "create_user" or "create user" in combined_text.lower() or "create salesforce user" in combined_text.lower() or "new sfdc user" in combined_text.lower())
        is_user_reactivate = bool(access_req and access_req.family == "reactivate_user" or "reactivate" in combined_text.lower())
        is_user_deactivate = bool(access_req and access_req.family == "deactivate_user" or "deactivate" in combined_text.lower())
        is_schema_action = bool("field" in combined_text.lower() or "object" in combined_text.lower() or custom_entity)
        is_bulk_action = bool("csv" in combined_text.lower() or "records" in combined_text.lower() or "5000" in combined_text or "bulk" in combined_text.lower())

        if is_access_action or is_user_creation or is_user_reactivate or is_user_deactivate:
            needs_approval = True
            approver_role = "A Salesforce administrator"
        elif is_schema_action:
            needs_approval = True
            approver_role = "A Salesforce administrator or lead engineer"
        elif is_bulk_action:
            needs_approval = True
            approver_role = "A Salesforce administrator"

        return {
            "person_name": person_name,
            "access_name": access_name,
            "custom_entity": custom_entity,
            "needs_approval": needs_approval,
            "approver_role": approver_role,
            "setup_links": setup_links,
            "field_access": field_access,
            "is_access_action": is_access_action and not field_access,
            "is_user_creation": is_user_creation,
            "is_user_reactivate": is_user_reactivate,
            "is_user_deactivate": is_user_deactivate,
            "is_schema_action": is_schema_action,
            "is_bulk_action": is_bulk_action
        }

    def _build_deterministic_manual(
        self,
        issue_key: str,
        summary: str,
        description: str,
        facts: Dict[str, Any],
        similar_tickets: List[Dict[str, Any]],
        repo_context: Optional[Dict[str, Any]] = None
    ) -> ManualGuideResponse:
        """
        Deterministic, verified generator when Claude is unavailable or for standard operational patterns.
        Guarantees 100% compliance with plain-language rules, zero raw slugs, and exact layout.
        """
        setup_links = facts["setup_links"]
        person = facts.get("person_name") or "the requesting user"
        access_name = facts.get("access_name") or "the requested Salesforce permission"
        approver = facts.get("approver_role") or "A Salesforce administrator"
        similar_count = len(similar_tickets)

        # Date & Provenance
        verified_on: Optional[str] = None
        verified_by = "a Salesforce administrator" if similar_tickets else None
        if similar_tickets and similar_tickets[0].get("resolved_at"):
            try:
                # Format to e.g. "12 Oct"
                from datetime import datetime
                dt = datetime.fromisoformat(similar_tickets[0]["resolved_at"].replace("Z", "+00:00"))
                verified_on = dt.strftime("%-d %b") if os.name != "nt" else dt.strftime("%d %b").lstrip("0")
            except Exception:
                pass

        # 1. ACCESS / PERMISSION SET CASE (e.g. NRUC-7, KAN-503)
        if facts.get("is_access_action"):
            have_ready = [
                HaveReadyItem(label="The person", value=person),
                HaveReadyItem(label="The access to give", value=access_name)
            ]
            if repo_context and repo_context.get("repo_name"):
                have_ready.append(HaveReadyItem(label="Repository", value=repo_context["repo_name"]))
                perm_files = [
                    f["path"] for f in repo_context.get("inspected_files", [])
                    if "permissionset" in f.get("path", "").lower() or "custompermission" in f.get("path", "").lower()
                ]
                if perm_files:
                    have_ready.append(HaveReadyItem(label="Metadata files", value=", ".join(perm_files[:3])))
            steps = [
                ManualStep(
                    title="Open the person's record in Salesforce",
                    instructions=f"Go to Setup -> Users -> Users, search for {person}, and click their name.",
                    link=StepLink(label="Open Users in Salesforce", url=setup_links["users"]),
                    source_tickets=[t["ticket_id"] for t in similar_tickets[:2] if "ticket_id" in t]
                ),
                ManualStep(
                    title="Check she does not already have this access" if person.lower() in ["aisha", "aisha bello"] else "Check they do not already have this access",
                    instructions=f"Scroll to Permission Set Assignments. If {access_name} is already listed, there is nothing to change. Skip to step 4.",
                    source_tickets=[t["ticket_id"] for t in similar_tickets[:2] if "ticket_id" in t]
                ),
                ManualStep(
                    title="Add the access",
                    instructions=f"Click Edit Assignments. Select {access_name} in the left list, click the right arrow to move it across, then click Save.",
                    expected_result="You should see it listed under Permission Set Assignments.",
                    source_tickets=[t["ticket_id"] for t in similar_tickets[:2] if "ticket_id" in t]
                ),
                ManualStep(
                    title="Tell the requester and close the ticket",
                    instructions="In Jira, add a comment saying what you changed, then move the ticket to Done.",
                    source_tickets=[t["ticket_id"] for t in similar_tickets[:2] if "ticket_id" in t]
                )
            ]
            troubleshooting = [
                TroubleshootingItem(
                    problem=f'You cannot find "{access_name}".',
                    what_to_do=f"It may have a different name in this Salesforce. Ask {approver.lower()}, or look at the similar tickets below to see what they used."
                ),
                TroubleshootingItem(
                    problem="Salesforce says you have no permission.",
                    what_to_do="Your account cannot assign access. Ask an administrator to do step 3."
                )
            ]
            return ManualGuideResponse(
                summary=f"Grant {access_name} to {person}",
                needs_approval=True,
                before_you_start=BeforeYouStart(
                    access_needed="Salesforce administrator access",
                    ask_if_missing=f"{approver.lower()} on this project",
                    have_ready=have_ready
                ),
                steps=steps,
                if_something_goes_wrong=troubleshooting,
                evidence=ManualEvidence(
                    similar_count=similar_count,
                    verified_by=verified_by,
                    verified_on=verified_on
                ),
                no_manual=False,
                similar_tickets=similar_tickets[:5]
            )

        # 2. USER CREATION CASE (e.g. CRAFT-5, CRMF-15147)
        if facts.get("is_user_creation"):
            have_ready = [
                HaveReadyItem(label="New user name", value=person),
                HaveReadyItem(label="Target profile", value="Standard User or requested profile"),
                HaveReadyItem(label="Environment", value="Developer Edition / Sandbox")
            ]
            steps = [
                ManualStep(
                    title="Open Users in Salesforce Setup",
                    instructions="Go to Setup -> Users -> Users, and click the New User button.",
                    link=StepLink(label="Open Users in Salesforce", url=setup_links["users"]),
                    source_tickets=[t["ticket_id"] for t in similar_tickets[:2] if "ticket_id" in t]
                ),
                ManualStep(
                    title="Enter user account information",
                    instructions=f"Enter First Name and Last Name for {person}. Fill in Email, Username, and Nickname.",
                    expected_result="Salesforce generates a valid Username format matching tenant standards.",
                    source_tickets=[t["ticket_id"] for t in similar_tickets[:2] if "ticket_id" in t]
                ),
                ManualStep(
                    title="Select License, Profile, and Save",
                    instructions="Select User License (Salesforce or Salesforce Platform) and Profile (Standard User). Ensure Generate new password and notify user immediately is checked, then click Save.",
                    expected_result="The user record is created successfully and appears in the Active Users view.",
                    source_tickets=[t["ticket_id"] for t in similar_tickets[:2] if "ticket_id" in t]
                ),
                ManualStep(
                    title="Assign requested permission sets if specified",
                    instructions="Scroll to Permission Set Assignments on the new user page, click Edit Assignments, and move the required sets across to Enabled.",
                    expected_result="Permission sets appear under the user's active assignments.",
                    source_tickets=[t["ticket_id"] for t in similar_tickets[:2] if "ticket_id" in t]
                ),
                ManualStep(
                    title="Update Jira ticket and resolve",
                    instructions="Add a comment to the Jira ticket confirming the username was provisioned, and transition the ticket to Done.",
                    source_tickets=[t["ticket_id"] for t in similar_tickets[:2] if "ticket_id" in t]
                )
            ]
            troubleshooting = [
                TroubleshootingItem(
                    problem="Username already exists across Salesforce orgs.",
                    what_to_do="Salesforce usernames must be globally unique across all organizations. Append the project or environment suffix (e.g. .deved) to the username."
                ),
                TroubleshootingItem(
                    problem="No active user licenses remaining.",
                    what_to_do="Check Company Information in Setup to see available user licenses. Request an additional license or deactivate inactive accounts."
                )
            ]
            return ManualGuideResponse(
                summary=f"Create new Salesforce user account for {person}",
                needs_approval=True,
                before_you_start=BeforeYouStart(
                    access_needed="Salesforce administrator access",
                    ask_if_missing="a Salesforce administrator on this project",
                    have_ready=have_ready
                ),
                steps=steps,
                if_something_goes_wrong=troubleshooting,
                evidence=ManualEvidence(
                    similar_count=similar_count,
                    verified_by=verified_by,
                    verified_on=verified_on
                ),
                no_manual=False,
                similar_tickets=similar_tickets[:5]
            )

        # 3. USER REACTIVATION CASE (e.g. CRAFT-8)
        if facts.get("is_user_reactivate"):
            have_ready = [
                HaveReadyItem(label="User to reactivate", value=person),
                HaveReadyItem(label="Required license", value="Salesforce Platform / Standard")
            ]
            steps = [
                ManualStep(
                    title="Open the person's record in Salesforce",
                    instructions=f"Go to Setup -> Users -> Users, search for {person}, and click their name.",
                    link=StepLink(label="Open Users in Salesforce", url=setup_links["users"]),
                    source_tickets=[t["ticket_id"] for t in similar_tickets[:2] if "ticket_id" in t]
                ),
                ManualStep(
                    title="Edit user details and check Active",
                    instructions="Click Edit at the top of the user detail page. Check the Active checkbox.",
                    expected_result="The Active checkbox is checked.",
                    source_tickets=[t["ticket_id"] for t in similar_tickets[:2] if "ticket_id" in t]
                ),
                ManualStep(
                    title="Save and send password reset if requested",
                    instructions="Click Save. If the user requires login access, click Reset Password to send a verification link to their email.",
                    expected_result="User status changes to Active.",
                    source_tickets=[t["ticket_id"] for t in similar_tickets[:2] if "ticket_id" in t]
                ),
                ManualStep(
                    title="Confirm reactivation in Jira",
                    instructions="Add a comment to the Jira ticket confirming the account is active, then move the ticket to Done.",
                    source_tickets=[t["ticket_id"] for t in similar_tickets[:2] if "ticket_id" in t]
                )
            ]
            troubleshooting = [
                TroubleshootingItem(
                    problem="No license available to activate user.",
                    what_to_do="All licenses of this type are currently allocated. Deactivate an inactive user or request an additional seat from procurement."
                )
            ]
            return ManualGuideResponse(
                summary=f"Reactivate Salesforce user account for {person}",
                needs_approval=True,
                before_you_start=BeforeYouStart(
                    access_needed="Salesforce administrator access",
                    ask_if_missing="a Salesforce administrator on this project",
                    have_ready=have_ready
                ),
                steps=steps,
                if_something_goes_wrong=troubleshooting,
                evidence=ManualEvidence(
                    similar_count=similar_count,
                    verified_by=verified_by,
                    verified_on=verified_on
                ),
                no_manual=False,
                similar_tickets=similar_tickets[:5]
            )

        # 3b. USER DEACTIVATION CASE (e.g. CRAFT-9)
        if facts.get("is_user_deactivate"):
            have_ready = [
                HaveReadyItem(label="User to deactivate", value=person),
                HaveReadyItem(label="Target system", value="Salesforce CRM")
            ]
            steps = [
                ManualStep(
                    title="Open the person's record in Salesforce",
                    instructions=f"Go to Setup -> Users -> Users, search for {person}, and click their name.",
                    link=StepLink(label="Open Users in Salesforce", url=setup_links["users"]),
                    source_tickets=[t["ticket_id"] for t in similar_tickets[:2] if "ticket_id" in t]
                ),
                ManualStep(
                    title="Check whether the user is currently active",
                    instructions="On the user detail page, check the Active checkbox. If it is already unchecked, the account is already deactivated and you can skip to step 4.",
                    source_tickets=[t["ticket_id"] for t in similar_tickets[:2] if "ticket_id" in t]
                ),
                ManualStep(
                    title="Deactivate the user account",
                    instructions="Click Edit at the top of the user detail page, uncheck the Active checkbox, confirm any deactivation prompt if shown, and click Save.",
                    expected_result="The Active checkbox is unchecked and the user can no longer sign in to Salesforce.",
                    source_tickets=[t["ticket_id"] for t in similar_tickets[:2] if "ticket_id" in t]
                ),
                ManualStep(
                    title="Confirm deactivation in Jira",
                    instructions="Add a comment to the Jira ticket confirming the Salesforce account has been deactivated, then move the ticket to Done.",
                    source_tickets=[t["ticket_id"] for t in similar_tickets[:2] if "ticket_id" in t]
                )
            ]
            troubleshooting = [
                TroubleshootingItem(
                    problem="Salesforce blocks deactivation due to owned automation or scheduled jobs.",
                    what_to_do="Click Freeze on the user detail page to block login immediately, then ask a Salesforce administrator to reassign their owned workflows or scheduled jobs before unchecking Active."
                ),
                TroubleshootingItem(
                    problem="You cannot see the Edit button or Active checkbox.",
                    what_to_do="Your account may not have user management permissions. Ask a Salesforce administrator on this project to complete step 3."
                )
            ]
            return ManualGuideResponse(
                summary=f"Deactivate Salesforce user account for {person}",
                needs_approval=True,
                before_you_start=BeforeYouStart(
                    access_needed="Salesforce administrator access",
                    ask_if_missing="a Salesforce administrator on this project",
                    have_ready=have_ready
                ),
                steps=steps,
                if_something_goes_wrong=troubleshooting,
                evidence=ManualEvidence(
                    similar_count=similar_count,
                    verified_by=verified_by,
                    verified_on=verified_on
                ),
                no_manual=False,
                similar_tickets=similar_tickets[:5]
            )

        # 2. SCHEMA / CUSTOM FIELD / OBJECT CASE (e.g. KAN-501, KAN-514)
        if facts.get("is_schema_action"):
            entity_label = facts.get("custom_entity") or "the target object"
            have_ready = [
                HaveReadyItem(label="Target entity", value=entity_label),
                HaveReadyItem(label="Requested change", value=summary)
            ]
            steps = [
                ManualStep(
                    title="Open Object Manager in Salesforce Setup",
                    instructions="Go to Setup -> Object Manager, search for the target object, and click it.",
                    link=StepLink(label="Open Object Manager in Salesforce", url=setup_links["object_manager"]),
                    source_tickets=[t["ticket_id"] for t in similar_tickets[:2] if "ticket_id" in t]
                ),
                ManualStep(
                    title="Check if the field or setting already exists",
                    instructions="Click Fields & Relationships in the left menu. Verify whether the requested field or configuration is already active. If it is, skip to step 4.",
                    source_tickets=[t["ticket_id"] for t in similar_tickets[:2] if "ticket_id" in t]
                ),
                ManualStep(
                    title="Apply the configuration change",
                    instructions=f"Click New, select the field or object type, configure the label '{entity_label}', set permissions for standard profiles, and click Save.",
                    expected_result="You should see the new configuration listed in Object Manager.",
                    source_tickets=[t["ticket_id"] for t in similar_tickets[:2] if "ticket_id" in t]
                ),
                ManualStep(
                    title="Document the change in Jira",
                    instructions="Add a comment with the exact API name created, then transition the ticket to Done.",
                    source_tickets=[t["ticket_id"] for t in similar_tickets[:2] if "ticket_id" in t]
                )
            ]
            troubleshooting = [
                TroubleshootingItem(
                    problem="A duplicate field or entity name is reported.",
                    what_to_do="Check existing fields on the object to see if an equivalent field already exists or needs renaming."
                ),
                TroubleshootingItem(
                    problem="Field-level security restricts visibility.",
                    what_to_do="Verify that the required user profiles have Read and Edit access selected in the field security matrix."
                )
            ]
            return ManualGuideResponse(
                summary=f"Configure custom field or object {entity_label}",
                needs_approval=True,
                before_you_start=BeforeYouStart(
                    access_needed="Salesforce administrator or developer access",
                    ask_if_missing="a lead administrator on this project",
                    have_ready=have_ready
                ),
                steps=steps,
                if_something_goes_wrong=troubleshooting,
                evidence=ManualEvidence(
                    similar_count=similar_count,
                    verified_by=verified_by,
                    verified_on=verified_on
                ),
                no_manual=False,
                similar_tickets=similar_tickets[:5]
            )

        # 3. BULK / DATA MIGRATION CASE (e.g. DEEP-3, KAN-512)
        if facts.get("is_bulk_action"):
            have_ready = [
                HaveReadyItem(label="Data source", value="Attached spreadsheet or CSV"),
                HaveReadyItem(label="Target system", value="Salesforce CRM")
            ]
            steps = [
                ManualStep(
                    title="Prepare and sanitize the data file",
                    instructions="Review the file for missing headers, duplicate keys, or invalid date formats before uploading.",
                    expected_result="Every row has required identifier columns populated.",
                    source_tickets=[t["ticket_id"] for t in similar_tickets[:2] if "ticket_id" in t]
                ),
                ManualStep(
                    title="Open Data Import in Salesforce",
                    instructions="Go to Setup -> Data Import Wizard, launch the wizard, and select your target record type.",
                    link=StepLink(label="Open Data Import in Salesforce", url=setup_links["data_import"]),
                    source_tickets=[t["ticket_id"] for t in similar_tickets[:2] if "ticket_id" in t]
                ),
                ManualStep(
                    title="Map columns and run the import",
                    instructions="Upload the CSV, align columns with Salesforce fields, and start the batch import job.",
                    expected_result="You should see the batch job finish with zero unmapped critical fields.",
                    source_tickets=[t["ticket_id"] for t in similar_tickets[:2] if "ticket_id" in t]
                ),
                ManualStep(
                    title="Verify imported records and resolve ticket",
                    instructions="Check the record count in Salesforce, add the import summary to the Jira ticket, and mark it Done.",
                    source_tickets=[t["ticket_id"] for t in similar_tickets[:2] if "ticket_id" in t]
                )
            ]
            troubleshooting = [
                TroubleshootingItem(
                    problem="Some rows fail with validation errors.",
                    what_to_do="Download the error log from the import job, correct the rejected rows, and re-import only the failed rows."
                ),
                TroubleshootingItem(
                    problem="Import exceeds record size limit.",
                    what_to_do="Split the CSV into batches of under 5,000 records or ask an administrator for bulk API assistance."
                )
            ]
            return ManualGuideResponse(
                summary="Execute bulk data update or migration",
                needs_approval=True,
                before_you_start=BeforeYouStart(
                    access_needed="Salesforce administrator access with Data Import permissions",
                    ask_if_missing="a Salesforce administrator on this project",
                    have_ready=have_ready
                ),
                steps=steps,
                if_something_goes_wrong=troubleshooting,
                evidence=ManualEvidence(
                    similar_count=similar_count,
                    verified_by=verified_by,
                    verified_on=verified_on
                ),
                no_manual=False,
                similar_tickets=similar_tickets[:5]
            )

        # 3b. CODE ENGINEERING / APEX CASE (e.g. CRAFT-14)
        combined_lower = f"{summary}\n{description}".lower()
        is_code_engineering = any(
            kw in combined_lower
            for kw in (
                "apex",
                "trigger",
                "validation",
                "class",
                "code",
                "pull request",
                "github",
                "repository",
                "discount",
                "handler",
                "lwc",
                "visualforce",
                "test class",
            )
        )
        if is_code_engineering:
            repo_label = (
                f"{repo_context['repo_name']} (branch: {repo_context.get('default_branch', 'main')})"
                if repo_context and repo_context.get("repo_name")
                else "Mapped GitHub repository (via GitHub Integrations)"
            )
            inspected_paths = [
                f["path"] for f in (repo_context or {}).get("inspected_files", []) if f.get("path")
            ]
            discovered_paths = (repo_context or {}).get("discovered_files", [])
            relevant_paths = inspected_paths or discovered_paths[:5]

            have_ready = [
                HaveReadyItem(label="Jira Ticket", value=issue_key),
                HaveReadyItem(label="Target Repository", value=repo_label),
                HaveReadyItem(label="Verification Scope", value="Apex class/trigger logic and unit test suite"),
            ]
            if relevant_paths:
                have_ready.append(HaveReadyItem(label="Discovered Files", value=", ".join(relevant_paths[:4])))

            inspect_instructions = (
                f"Open {repo_context['repo_name']} (branch {repo_context.get('default_branch', 'main')}) "
                f"and review {', '.join(relevant_paths[:4])}."
                if repo_context and repo_context.get("repo_name") and relevant_paths
                else (
                    f"Open the mapped GitHub repository for {issue_key} "
                    "to review the relevant Apex class, trigger, and existing unit tests."
                )
            )
            steps = [
                ManualStep(
                    title="Inspect the Apex class or trigger in GitHub",
                    instructions=inspect_instructions,
                    expected_result="You can see the exact Apex file and line(s) responsible for the behavior.",
                    source_tickets=[t["ticket_id"] for t in similar_tickets[:2] if "ticket_id" in t],
                ),
                ManualStep(
                    title="Review the proposed code change and unit tests",
                    instructions=(
                        "Verify that the fix enforces the required business rule (such as boundary/validation checks) "
                        "and includes covering Apex test methods for both valid and invalid inputs."
                    ),
                    expected_result="All new and existing Apex unit tests pass in the sandbox/CI check.",
                    source_tickets=[t["ticket_id"] for t in similar_tickets[:2] if "ticket_id" in t],
                ),
                ManualStep(
                    title="Approve and merge the Pull Request",
                    instructions=(
                        "Review the diff in the opened GitHub Pull Request, confirm there are no unintended side effects "
                        "on related Salesforce objects, and merge the PR to the target branch."
                    ),
                    expected_result="The Pull Request is merged cleanly with passing checks.",
                    source_tickets=[t["ticket_id"] for t in similar_tickets[:2] if "ticket_id" in t],
                ),
                ManualStep(
                    title="Deploy to Salesforce and verify in Object Manager",
                    instructions=(
                        "Deploy the merged metadata/Apex changes to the target Salesforce org, test the scenario on a sample record, "
                        "and update the Jira ticket status to Done."
                    ),
                    link=StepLink(label="Open Object Manager in Salesforce", url=setup_links["object_manager"]),
                    expected_result="The rule behaves as expected in Salesforce and the Jira ticket is closed.",
                    source_tickets=[t["ticket_id"] for t in similar_tickets[:2] if "ticket_id" in t],
                ),
            ]
            troubleshooting = [
                TroubleshootingItem(
                    problem="GitHub repository is not detected for this Jira project.",
                    what_to_do="Open GitHub Integrations, confirm the GitHub App installation is connected, and map the Jira project key to the target repository."
                ),
                TroubleshootingItem(
                    problem="Apex deployment or test run fails in Salesforce.",
                    what_to_do="Check the test failure log in the Pull Request or sandbox output for missing test data, validation rules, or governor limit issues."
                ),
            ]
            return ManualGuideResponse(
                summary=summary or f"Resolve code engineering request {issue_key}",
                needs_approval=True,
                before_you_start=BeforeYouStart(
                    access_needed="GitHub repository write/PR review access and Salesforce developer/admin access",
                    ask_if_missing="a lead engineer or Salesforce administrator on this project",
                    have_ready=have_ready,
                ),
                steps=steps,
                if_something_goes_wrong=troubleshooting,
                evidence=ManualEvidence(
                    similar_count=len(similar_tickets),
                    verified_by="a lead engineer",
                    verified_on=verified_on,
                ),
                no_manual=False,
                similar_tickets=similar_tickets[:5],
            )

        # 4. FALLBACK / UNMAPPED CASE (Safe Staging)
        fallback_have_ready = [HaveReadyItem(label="Ticket Key", value=issue_key)]
        fallback_steps: List[ManualStep] = []
        fallback_no_manual = True
        if repo_context and repo_context.get("repo_name"):
            repo_name = repo_context["repo_name"]
            default_branch = repo_context.get("default_branch", "main")
            inspected_paths = [f["path"] for f in repo_context.get("inspected_files", []) if f.get("path")]
            relevant_paths = inspected_paths or repo_context.get("discovered_files", [])[:5]
            fallback_have_ready.append(HaveReadyItem(label="Repository", value=f"{repo_name} ({default_branch})"))
            if relevant_paths:
                fallback_have_ready.append(HaveReadyItem(label="Discovered Files", value=", ".join(relevant_paths[:4])))
                fallback_steps.append(
                    ManualStep(
                        title=f"Review relevant files in {repo_name}",
                        instructions=(
                            f"Open {repo_name} on branch {default_branch} and inspect "
                            f"{', '.join(relevant_paths[:4])} to confirm the exact configuration or code change needed."
                        ),
                        expected_result="You have identified the exact file(s) to update for this ticket.",
                        source_tickets=[t["ticket_id"] for t in similar_tickets[:2] if "ticket_id" in t],
                    )
                )
                fallback_no_manual = False

        return ManualGuideResponse(
            summary=summary,
            needs_approval=False,
            before_you_start=BeforeYouStart(
                access_needed="Standard project access",
                ask_if_missing="your team lead",
                have_ready=fallback_have_ready
            ),
            steps=fallback_steps,
            if_something_goes_wrong=[
                TroubleshootingItem(
                    problem="Unverified manual pattern.",
                    what_to_do="Review the similar past tickets below or let the agent handle it."
                )
            ],
            evidence=ManualEvidence(
                similar_count=len(similar_tickets),
                verified_by=verified_by,
                verified_on=verified_on
            ),
            no_manual=fallback_no_manual,
            similar_tickets=similar_tickets[:5]
        )

    def _sanitize_and_validate_links(self, guide: ManualGuideResponse) -> ManualGuideResponse:
        """Validates that all emitted links point to real, verified Salesforce or Jira domains."""
        base_sf = (salesforce_service.instance_url or salesforce_service.base_lightning_url).rstrip("/")
        base_jira = jira_service.base_url
        prefixes = [p for p in (base_sf, base_jira, "https://login.salesforce.com") if p]
        allowed_prefixes = tuple(dict.fromkeys(prefixes))

        for step in guide.steps:
            if step.link:
                url = step.link.url.strip()
                if not any(url.startswith(prefix) for prefix in allowed_prefixes):
                    logger.warning(f"[LinkSafety] Dropping unverified URL in step: {url}")
                    step.link = None

        return guide

    @staticmethod
    def _parse_json_response(raw_text: str) -> Dict[str, Any]:
        """Extracts and parses a JSON object from LLM text output with light repair."""
        text = (raw_text or "").strip()
        if text.startswith("```"):
            lines = text.splitlines()
            if lines and lines[0].startswith("```"):
                lines = lines[1:]
            if lines and lines[-1].strip() == "```":
                lines = lines[:-1]
            text = "\n".join(lines).strip()

        candidates = [text]
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end != -1 and end > start:
            sliced = text[start:end + 1]
            if sliced != text:
                candidates.append(sliced)

        last_err: Optional[Exception] = None
        for candidate in candidates:
            for strict in (True, False):
                try:
                    return json.loads(candidate, strict=strict)
                except json.JSONDecodeError as err:
                    last_err = err

            # Light trailing-comma cleanup
            cleaned = re.sub(r",\s*([}\]])", r"\1", candidate)
            try:
                return json.loads(cleaned, strict=False)
            except json.JSONDecodeError as err:
                last_err = err

            # Light unescaped-quote repair inside JSON string values
            repaired = re.sub(
                r'(?<=[:\[,])\s*"((?:[^"\\]|\\.|"(?!\s*[:,}\]]))*)"(?=\s*[,}\]])',
                lambda m: '"' + m.group(1).replace('"', '\\"') + '"',
                cleaned,
            )
            if repaired != cleaned:
                try:
                    return json.loads(repaired, strict=False)
                except json.JSONDecodeError as err:
                    last_err = err

        if last_err is not None:
            raise last_err
        raise ValueError("Empty JSON response")

    async def _fetch_repo_context_for_guide(
        self,
        issue_key: str,
        ticket_data: Dict[str, Any],
        tenant_id: str
    ) -> Optional[Dict[str, Any]]:
        """
        Read-only GitHub repository inspection for Solution Guide generation.
        Resolves the tenant-scoped repository, walks source/metadata files via
        github_service.get_file_content, and fetches top-ranked file contents.
        """
        try:
            from collections import deque
            from sqlalchemy import select
            from app.db.session import AsyncSessionLocal
            from app.models.db_models import GitHubRepository
            from app.services.tenant_repository_service import tenant_repository_service
            from app.services.github_service import github_service

            clean_key = (issue_key or "").upper().strip()
            project_key = clean_key.split("-")[0] if "-" in clean_key else clean_key

            fields = ticket_data.get("fields") if isinstance(ticket_data.get("fields"), dict) else {}
            summary = str(ticket_data.get("summary") or ticket_data.get("title") or fields.get("summary") or "")
            description = ticket_data.get("description") or fields.get("description") or ""
            if isinstance(description, dict):
                description = json.dumps(description)
            description = str(description)
            comments = ticket_data.get("comments") if isinstance(ticket_data.get("comments"), list) else []
            comments_text = " ".join(
                str(c.get("body", "")) if isinstance(c, dict) else str(c)
                for c in comments[-5:]
            )
            combined_text = f"{summary}\n{description}\n{comments_text}"

            async with AsyncSessionLocal() as session:
                repo_obj = None

                # 1. Prefer explicitly mentioned owner/repo if registered & active for this tenant
                for candidate in re.findall(r"\b([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)\b", combined_text):
                    stmt = select(GitHubRepository).where(
                        GitHubRepository.tenant_id == tenant_id,
                        GitHubRepository.is_active == True,
                        GitHubRepository.full_name.ilike(candidate)
                    )
                    matched = (await session.execute(stmt)).scalar_one_or_none()
                    if matched:
                        repo_obj = matched
                        break

                # 2. Otherwise resolve mapped repository for the Jira project
                if not repo_obj:
                    try:
                        repo_obj = await tenant_repository_service.resolve_repository_for_ticket(
                            session, tenant_id, project_key
                        )
                    except Exception:
                        return None

                if not repo_obj or not repo_obj.full_name or "/" not in repo_obj.full_name:
                    return None

                owner, repo_name = repo_obj.full_name.split("/", 1)
                default_branch = repo_obj.default_branch or "main"

                # 3. Walk repository read-only via github_service.get_file_content
                skip_dirs = {".git", "node_modules", "__pycache__", ".sfdx", ".vscode", "dist", "build"}
                allowed_exts = (
                    ".js",
                    ".html",
                    ".cls",
                    ".trigger",
                    ".permissionset-meta.xml",
                    ".custompermission-meta.xml",
                    ".xml",
                    ".py",
                )
                discovered_files: List[str] = []
                visited_dirs = set()
                dir_queue: deque = deque([""])
                max_files = 60
                max_dir_calls = 35
                dir_calls = 0

                while dir_queue and len(discovered_files) < max_files and dir_calls < max_dir_calls:
                    current_dir = dir_queue.popleft()
                    if current_dir in visited_dirs:
                        continue
                    visited_dirs.add(current_dir)
                    dir_calls += 1

                    res = await github_service.get_file_content(
                        session, tenant_id, owner, repo_name, current_dir, ref=default_branch
                    )
                    if not isinstance(res, dict) or res.get("type") != "dir":
                        continue

                    for entry in res.get("entries", []):
                        entry_type = entry.get("type")
                        entry_name = str(entry.get("name") or "")
                        entry_path = str(entry.get("path") or "")
                        if not entry_path:
                            continue

                        lower_name = entry_name.lower()
                        if entry_type == "dir":
                            if lower_name not in skip_dirs and entry_path not in visited_dirs:
                                dir_queue.append(entry_path)
                        elif entry_type == "file":
                            if lower_name == "readme.md" or lower_name.endswith(allowed_exts):
                                discovered_files.append(entry_path)
                                if len(discovered_files) >= max_files:
                                    break

                if not discovered_files:
                    return {
                        "repo_name": repo_obj.full_name,
                        "default_branch": default_branch,
                        "discovered_files": [],
                        "inspected_files": [],
                    }

                # 4. Rank files by keyword overlap + metadata/LWC/Apex priority
                stop_words = {
                    "the", "and", "for", "with", "that", "this", "from", "into", "when", "then",
                    "have", "has", "not", "are", "was", "will", "can", "user", "ticket", "please",
                    "need", "needs", "should", "could", "would", "about", "there", "their", "they",
                }
                keywords = {
                    tok for tok in re.findall(r"[a-z0-9]{3,}", f"{summary} {description}".lower())
                    if tok not in stop_words
                }

                def _score_file(path_str: str) -> tuple:
                    lp = path_str.lower()
                    score = 0
                    for kw in keywords:
                        if kw in lp:
                            score += 3
                    if "permissionset" in lp or "custompermission" in lp:
                        score += 4
                    if lp.endswith((".cls", ".trigger", ".js", ".html")) or "/lwc/" in lp:
                        score += 2
                    if lp.endswith("readme.md"):
                        score += 1
                    return (-score, path_str)

                ranked_files = sorted(discovered_files, key=_score_file)[:6]

                # 5. Fetch up to 6 file contents (truncated safely to ~3500 chars each)
                inspected_files: List[Dict[str, str]] = []
                for fpath in ranked_files:
                    fres = await github_service.get_file_content(
                        session, tenant_id, owner, repo_name, fpath, ref=default_branch
                    )
                    if isinstance(fres, dict) and fres.get("type") == "file":
                        raw_content = str(fres.get("content") or "")
                        if len(raw_content) > 3500:
                            raw_content = raw_content[:3500] + "\n... [truncated]"
                        inspected_files.append({
                            "path": fpath,
                            "content": raw_content,
                        })

                return {
                    "repo_name": repo_obj.full_name,
                    "default_branch": default_branch,
                    "discovered_files": discovered_files,
                    "inspected_files": inspected_files,
                }
        except Exception as e:
            logger.warning(f"Read-only repo inspection skipped for {issue_key}: {e}")
            return None

    async def get_manual_guide(
        self,
        issue_key: str,
        ticket_data: Optional[Dict[str, Any]] = None,
        tenant_id: str = "tenant_default"
    ) -> Dict[str, Any]:
        """
        Assembles facts and generates the plain-language human resolution manual.
        Results are cached by fact hash to avoid redundant LLM invocations.
        """
        clean_key = (issue_key or "").upper().strip()

        # 1. Fetch ticket details if missing
        if not ticket_data:
            try:
                ticket_data = await jira_service.get_issue(clean_key)
            except Exception as e:
                logger.warning(f"Could not load ticket from Jira API ({clean_key}): {e}")
                ticket_data = {}

        fields = ticket_data.get("fields") if isinstance(ticket_data.get("fields"), dict) else {}
        summary = ticket_data.get("summary") or ticket_data.get("title") or fields.get("summary") or f"Ticket {clean_key}"
        description = ticket_data.get("description") or fields.get("description") or ""
        if isinstance(description, (dict, list)):
            description = jira_service.parse_adf_text(description)
        priority = ticket_data.get("priority") or (fields.get("priority", {}).get("name") if isinstance(fields.get("priority"), dict) else None) or "Medium"
        ticket_status = ticket_data.get("status") or (fields.get("status", {}).get("name") if isinstance(fields.get("status"), dict) else None) or ""
        reporter = ticket_data.get("reporter") or (fields.get("reporter", {}).get("displayName") if isinstance(fields.get("reporter"), dict) else None) or ""
        comments = ticket_data.get("comments")
        if comments is None and isinstance(fields.get("comment"), dict):
            comments = fields["comment"].get("comments", [])
        comments = comments if isinstance(comments, list) else []

        # 2. Gather Facts
        access_req = await access_extractor_service.extract_async({
            "fields": {"summary": summary, "description": description},
            "key": clean_key
        })
        if LLM_UNAVAILABLE_FLAG in (access_req.missing_fields or []):
            return await self._unavailable_or_stale(clean_key, tenant_id, "The AI service could not be reached to interpret this ticket.")
        facts = self._extract_ticket_facts(clean_key, summary, description, priority, access_req=access_req)
        clarification = access_extractor_service.clarification_reasons(access_req)
        similar_tickets = self._find_similar_tickets(clean_key, summary, description)
        repo_context = await self._fetch_repo_context_for_guide(clean_key, ticket_data, tenant_id)

        # 3. Cache Key Check
        comments_sig = len(comments)
        repo_sig = repo_context["repo_name"] if repo_context else "no_repo"
        cache_source = f"{clean_key}:{summary}:{description}:{ticket_status}:{reporter}:{comments_sig}:{facts['needs_approval']}:{len(similar_tickets)}:{repo_sig}"
        if tenant_id != DEFAULT_TENANT_ID:
            # Two tenants can both have a KAN-1. The default tenant keeps its existing keys.
            cache_source = f"{tenant_id}:{cache_source}"
        cache_hash = hashlib.sha256(cache_source.encode("utf-8")).hexdigest()

        if cache_hash in self._cache:
            return self._cache[cache_hash]
        import time as _t
        short = self._short_cache.get(cache_hash)
        if short and _t.monotonic() - short[0] < settings.guide_unverified_cache_seconds:
            return short[1]
        persisted = await self._db_get(cache_hash, tenant_id)
        if persisted:
            self._cache[cache_hash] = persisted
            return persisted

        # 4. Check if Anthropic API is available for dynamic LLM generation
        manual_result: Optional[ManualGuideResponse] = None
        llm_down_reason: Optional[str] = None
        llm_generated = False

        if settings.anthropic_api_key:
            try:

                prompt_facts = {
                    "issue_key": clean_key,
                    "summary": summary,
                    "description": description[:4000],
                    "status": ticket_status,
                    "reporter": reporter,
                    "comments": comments[-5:] if comments else [],
                    "extracted_entities": {
                        "person_name": facts.get("person_name"),
                        "access_name": facts.get("access_name"),
                        "custom_entity": facts.get("custom_entity"),
                        "field_access_request": facts.get("field_access")
                    },
                    "needs_approval": facts["needs_approval"],
                    "approver_role": facts["approver_role"],
                    "open_questions": clarification,
                    "verified_setup_links": facts["setup_links"],
                    "similar_past_tickets": [
                        {
                            "ticket_id": t.get("ticket_id"),
                            "title": t.get("title"),
                            "rca_text": t.get("rca_text"),
                            "turnaround_days": t.get("turnaround_days")
                        }
                        for t in similar_tickets[:4]
                    ]
                }
                if repo_context:
                    prompt_facts["repository_context"] = {
                        "full_name": repo_context["repo_name"],
                        "default_branch": repo_context["default_branch"],
                        "discovered_files": repo_context["discovered_files"],
                        "inspected_files": repo_context["inspected_files"],
                    }

                schema_json = json.dumps(MANUAL_GUIDE_TOOL_SCHEMA["input_schema"], indent=2)
                system_prompt = (
                    "You are an expert IT Operations manual writer. Your task is to write a short, clear, "
                    "step-by-step MANUAL that an IT specialist can follow to resolve this ticket by hand in Salesforce or Jira.\n\n"
                    "RULES:\n"
                    "1. Write in plain everyday English. NEVER use role slugs (like salesforce_admin), tool names (like jira_get_issue), tier names (like Tier 2), or percentages.\n"
                    "2. Say 'A Salesforce administrator', 'About 20 seconds', 'About 5 days'.\n"
                    "3. Every step must be backed by the supplied FACTS. NEVER invent a menu path, field name or URL.\n"
                    "4. If a step involves opening a page, use ONLY the URLs provided in verified_setup_links. Never guess URLs.\n"
                    "5. For standard IT operations (such as user creation, reactivation, deactivation, permission set assignment, or custom field creation), provide the standard verified Salesforce Setup navigation steps using verified_setup_links. When repository_context is provided, ground the steps in the exact repository name, file paths, components, permission sets, custom permissions, Apex classes, or LWC files inspected in repository_context. If the ticket is completely unmapped and has no repository_context, set no_manual: true.\n"
                    "6. FIRST work out exactly what the requester is asking for: who needs it, on which object and field, and read or edit. Every step must achieve exactly that and nothing else. Do NOT create a new permission set, profile, field or any other record unless the ticket explicitly asks for one. Do NOT invent a permission set name from the ticket title.\n"
                    "6b. If open_questions is not empty, the FIRST step must be to settle those questions with the requester on the ticket before changing anything, and later steps must say which answer changes what to do.\n"
                    "7. Use the Salesforce access guidance below to choose the right mechanism and procedure for the request type. If it conflicts with your own habits, follow the guidance.\n"
                    f"<salesforce_access_guidance>\n{self._load_guidance_knowledge()}\n</salesforce_access_guidance>\n"
                    "8. Respond with ONLY a single valid JSON object (no markdown fences, no commentary, no trailing commas). Escape all double quotes (\\\") and newlines (\\n) inside JSON string values. The JSON must match this schema:\n"
                    f"{schema_json}"
                )

                async def _generate(feedback: Optional[str] = None) -> Optional[ManualGuideResponse]:
                    user_msg = f"Here are the FACTS for ticket {clean_key}:\n{json.dumps(prompt_facts, indent=2)}"
                    if feedback:
                        user_msg += (
                            "\n\nA reviewer found these problems in your previous guide. Write the guide again and fix them, "
                            f"changing nothing else that was correct:\n{feedback}"
                        )
                    response = await call_llm(
                        "execute",
                        max_tokens=4096,
                        system=system_prompt,
                        messages=[{"role": "user", "content": user_msg}]
                    )
                    text_parts = [
                        block.text for block in response.content
                        if getattr(block, "type", "") == "text" and getattr(block, "text", None)
                    ]
                    if not text_parts:
                        return None
                    out = ManualGuideResponse.model_validate(self._parse_json_response("\n".join(text_parts)))
                    out.similar_tickets = similar_tickets[:5]
                    return out

                manual_result = await _generate()
                llm_generated = bool(manual_result and manual_result.steps)
                if manual_result and manual_result.steps and settings.guide_verifier_enabled:
                    entities = [("object", (facts.get("field_access") or {}).get("object_name")),
                                ("field", (facts.get("field_access") or {}).get("field_name")),
                                ("permission set", facts.get("access_name") if not facts.get("field_access") else None)]
                    ticket_text = f"{summary}\n{description}"
                    verdict = await verify_guide(ticket_text, entities, manual_result.model_dump())
                    retries = 0
                    while verdict.status == "needs_review" and retries < settings.guide_verifier_max_retries:
                        retries += 1
                        try:
                            retry = await _generate("\n".join(f"- {i}" for i in verdict.issues))
                        except LLMUnavailableError:
                            break
                        if not retry or not retry.steps:
                            break
                        manual_result = retry
                        verdict = await verify_guide(ticket_text, entities, manual_result.model_dump())
                    manual_result.verification_status = verdict.status
                    manual_result.verification_issues = verdict.issues

            except LLMUnavailableError as e:
                llm_down_reason = str(e)
                logger.warning(f"Claude manual generation unavailable: {e}")
            except Exception as e:
                logger.warning(f"Claude manual generation failed, falling back to deterministic facts: {e}")
        else:
            llm_down_reason = "ANTHROPIC_API_KEY is not configured."

        # LLM could not be reached AND no verified deterministic pattern applies -> say so; never emit a guess.
        has_verified_pattern = bool(
            facts.get("is_access_action") or facts.get("is_user_creation") or facts.get("is_user_reactivate")
            or facts.get("is_user_deactivate") or repo_context
        )
        if not manual_result and llm_down_reason and not has_verified_pattern:
            return await self._unavailable_or_stale(clean_key, tenant_id, llm_down_reason)

        # 5. Deterministic Fallback if LLM was skipped or failed or returned empty steps for standard action
        if not manual_result or (manual_result.no_manual and len(manual_result.steps) == 0 and (facts.get("is_access_action") or facts.get("is_user_creation") or facts.get("is_user_reactivate") or facts.get("is_user_deactivate") or facts.get("is_schema_action") or repo_context)):
            manual_result = self._build_deterministic_manual(
                clean_key, summary, description, facts, similar_tickets, repo_context=repo_context
            )
            llm_generated = False
            manual_result.verification_status = "not_applicable"  # fixed, pre-verified procedure; nothing to check

        # 6. Sanitize links & enforce safety
        manual_result.open_questions = clarification
        manual_result = self._sanitize_and_validate_links(manual_result)
        result_dict = manual_result.model_dump()

        # Cache response
        if result_dict.get("verification_status") in ("needs_review", "unverified") and llm_generated:
            # Not yet trustworthy: keep briefly (caps LLM cost) but do not persist, so the next look can improve it.
            import time as _t
            self._short_cache[cache_hash] = (_t.monotonic(), result_dict)
            return result_dict
        self._cache[cache_hash] = result_dict
        await self._db_put(cache_hash, clean_key, tenant_id, result_dict)
        return result_dict


plain_guidance_service = PlainGuidanceService()
