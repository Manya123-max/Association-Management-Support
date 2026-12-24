import logging
from typing import Dict, Any, List, Optional
from datetime import datetime, timezone

logger = logging.getLogger("access_comment_service")

class AccessCommentService:
    """
    Jira Comment Formatting Engine:
    Formats human-readable markdown comments for Jira tickets detailing:
    - Step 5: Execution Plan (Before -> Expected After, Tier, Approver Status)
    - Step 6: Needs Info (Missing required fields / ambiguous records)
    - Step 11: Final Verified Result (Execution Log, Readback Comparison, Timestamp)
    """

    def format_plan_comment(self, plan: Dict[str, Any]) -> str:
        ticket = plan.get("ticket_key")
        env = str(plan.get("env") or "production").upper()
        tier = plan.get("tier", 1)
        req_approval = plan.get("requires_approval", False)
        reasons = plan.get("approval_reasons", [])

        ops_text = []
        for idx, op in enumerate(plan.get("operations", []), start=1):
            status = f" ({op.get('status')})" if op.get("status") else ""
            ops_text.append(f"{idx}. `{op.get('op')}`{status} - Target: {op.get('username_or_email') or op.get('email') or op.get('permission_set_name')}")

        before = plan.get("before", {})
        after = plan.get("expected_after", {})

        approval_badge = "🔴 Tier 2 (Human Approval Required)" if req_approval else "🟢 Tier 1 (Autonomous Execution Approved)"
        reasons_text = "\n".join([f"- {r}" for r in reasons]) if reasons else "- All security policy guardrails passed."

        comment = (
            f"🤖 **NexusOps AI Agent — Execution Plan Generated**\n\n"
            f"**Environment**: `{env}` | **Governance Tier**: {approval_badge}\n\n"
            f"### 📋 Planned Operations\n"
            + ("\n".join(ops_text) if ops_text else "No operations required.") + "\n\n"
            f"### 🔄 State Transition Plan\n"
            f"| Attribute | Current (Before) | Expected (After) |\n"
            f"|---|---|---|\n"
            f"| Is Active | `{before.get('is_active')}` | `{after.get('is_active')}` |\n"
            f"| Profile | `{before.get('profile') or 'None'}` | `{after.get('profile') or 'None'}` |\n"
            f"| Permission Sets | `{', '.join(before.get('permission_sets', [])) or 'None'}` | `{', '.join(after.get('permission_sets', [])) or 'None'}` |\n\n"
            f"### 🛡️ Policy & Approval Status\n"
            f"{reasons_text}\n"
        )
        return comment

    def format_needs_info_comment(self, missing_fields: List[str], reasons: List[str]) -> str:
        missing_text = "\n".join([f"- `{f}`" for f in missing_fields]) if missing_fields else ""
        reasons_text = "\n".join([f"- {r}" for r in reasons]) if reasons else ""

        comment = (
            f"⚠️ **NexusOps AI Agent — Action Required (Needs Info)**\n\n"
            f"The AI Agent could not process this ticket autonomously due to missing or ambiguous parameters:\n\n"
            + (f"**Missing Required Fields**:\n{missing_text}\n\n" if missing_text else "")
            + (f"**Details / Ambiguities**:\n{reasons_text}\n\n" if reasons_text else "")
            + "Please update the ticket summary/description or custom fields with the missing details. **Zero writes have been performed.**"
        )
        return comment

    def format_result_comment(self, plan: Dict[str, Any], verification: Dict[str, Any], actor: str = "NexusOps Coordinator") -> str:
        ticket = plan.get("ticket_key")
        timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        verified = verification.get("verified", False)
        mismatches = verification.get("mismatches", [])

        if verified:
            comment = (
                f"✅ **NexusOps AI Agent — Execution & Verification Complete**\n\n"
                f"**Timestamp**: `{timestamp}` | **Actor**: `{actor}`\n\n"
                f"### 🎯 Verified Salesforce State\n"
                f"All requested changes were executed through the policy-guarded MCP gateway and verified via post-write readback SOQL query:\n\n"
                f"- **Active Status**: `{verification.get('live_state', {}).get('is_active')}`\n"
                f"- **Assigned Profile**: `{verification.get('live_state', {}).get('profile') or 'None'}`\n"
                f"- **Assigned Permission Sets**: `{', '.join(verification.get('live_state', {}).get('permission_sets', [])) or 'None'}`\n\n"
                f"Ticket workflow transition: **Resolved**."
            )
        else:
            mismatches_text = "\n".join([f"- ❌ {m}" for m in mismatches])
            comment = (
                f"🚨 **NexusOps AI Agent — Post-Write Readback Mismatch**\n\n"
                f"**Timestamp**: `{timestamp}` | **Actor**: `{actor}`\n\n"
                f"Execution occurred, but post-write readback verification detected state discrepancies:\n\n"
                f"{mismatches_text}\n\n"
                f"Ticket workflow transition: **Needs Human**. **Ticket remains open.**"
            )

        return comment

access_comment_service = AccessCommentService()
