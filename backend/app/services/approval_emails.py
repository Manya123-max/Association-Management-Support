"""
Wording for the approval emails.

Plain language, no jargon, and never a link that performs the action: the button opens the
request in the console, where approving is a separate, deliberate step.
"""
import html
from datetime import datetime
from typing import Any, Dict, List, Optional


def _escape_lines(lines: List[str]) -> str:
    return "".join(f"<li>{html.escape(line)}</li>" for line in lines)


def _wrap(title: str, intro: str, body_html: str, button_label: str = "", button_url: str = "", footer: str = "") -> str:
    button = (
        f'<p style="margin:24px 0;"><a href="{html.escape(button_url)}" '
        f'style="background:#7c3aed;color:#ffffff;padding:12px 20px;border-radius:10px;'
        f'text-decoration:none;font-weight:bold;display:inline-block;">{html.escape(button_label)}</a></p>'
        if button_url and button_label else ""
    )
    return f"""<!DOCTYPE html>
<html><body style="margin:0;padding:24px;background:#f8fafc;font-family:-apple-system,Segoe UI,Helvetica,Arial,sans-serif;color:#0f172a;">
  <div style="max-width:560px;margin:0 auto;background:#ffffff;border:1px solid #e2e8f0;border-radius:16px;padding:28px;">
    <h1 style="margin:0 0 8px;font-size:18px;">{html.escape(title)}</h1>
    <p style="margin:0 0 16px;font-size:14px;line-height:1.6;color:#334155;">{html.escape(intro)}</p>
    {body_html}
    {button}
    <p style="margin:16px 0 0;font-size:12px;color:#64748b;line-height:1.6;">{html.escape(footer)}</p>
  </div>
</body></html>"""


def approval_request_email(
    *,
    approver_name: str,
    ticket_id: str,
    title: str,
    action_summary: Optional[str],
    risk_notes: List[str],
    requested_by: Optional[str],
    review_url: str,
    expires_at: datetime,
) -> Dict[str, str]:
    expiry = expires_at.strftime("%d %b %Y at %H:%M UTC")
    first_name = (approver_name or "there").split()[0]

    text_lines = [
        f"Hello {first_name},",
        "",
        f"{ticket_id} needs your approval before anything is changed.",
        "",
        f"What is being asked for: {title}",
    ]
    if action_summary:
        text_lines += ["", f"What the agent would do: {action_summary}"]
    if risk_notes:
        text_lines += ["", "Why this needs your approval:"] + [f"  - {note}" for note in risk_notes]
    if requested_by:
        text_lines += ["", f"Requested by: {requested_by}"]
    text_lines += [
        "",
        "Review it and decide here:",
        review_url,
        "",
        f"This request expires on {expiry}.",
        "Nothing has been changed in Salesforce, and nothing will be until you approve.",
        "Opening this link only shows you the request; approving is a separate step.",
    ]

    body_html = f"""
    <p style="margin:0 0 6px;font-size:14px;"><strong>What is being asked for</strong><br>{html.escape(title)}</p>
    {f'<p style="margin:12px 0 6px;font-size:14px;"><strong>What the agent would do</strong><br>{html.escape(action_summary)}</p>' if action_summary else ''}
    {f'<p style="margin:12px 0 6px;font-size:14px;"><strong>Why this needs your approval</strong></p><ul style="margin:0;padding-left:20px;font-size:14px;color:#334155;line-height:1.6;">{_escape_lines(risk_notes)}</ul>' if risk_notes else ''}
    {f'<p style="margin:12px 0 0;font-size:13px;color:#475569;">Requested by {html.escape(requested_by)}</p>' if requested_by else ''}
    """
    return {
        "subject": f"Approval needed: {ticket_id} — {title}"[:200],
        "text": "\n".join(text_lines),
        "html": _wrap(
            title=f"{ticket_id} needs your approval",
            intro="Nothing has been changed yet, and nothing will be until you approve.",
            body_html=body_html,
            button_label="Review this request",
            button_url=review_url,
            footer=f"This request expires on {expiry}. Opening the link only shows you the request; "
                   f"approving is a separate step in the console.",
        ),
    }


def decision_email(
    *,
    requester_name: str,
    ticket_id: str,
    title: str,
    decision: str,
    decided_by: str,
    comments: Optional[str],
    ticket_url: str,
) -> Dict[str, str]:
    approved = decision.upper() == "APPROVED"
    first_name = (requester_name or "there").split()[0]
    headline = "was approved" if approved else "was not approved"

    text_lines = [
        f"Hello {first_name},",
        "",
        f"Your request on {ticket_id} {headline}.",
        "",
        f"Request: {title}",
        f"Decided by: {decided_by}",
    ]
    if comments:
        text_lines += ["", f"Their note: {comments}"]
    text_lines += [
        "",
        ("The agent will now carry out the change and you will hear again when it is done."
         if approved else "Nothing has been changed. Reply on the ticket if you would like to discuss it."),
        "",
        ticket_url,
    ]

    body_html = f"""
    <p style="margin:0 0 6px;font-size:14px;"><strong>Request</strong><br>{html.escape(title)}</p>
    <p style="margin:12px 0 6px;font-size:14px;"><strong>Decided by</strong><br>{html.escape(decided_by)}</p>
    {f'<p style="margin:12px 0 6px;font-size:14px;"><strong>Their note</strong><br>{html.escape(comments)}</p>' if comments else ''}
    """
    return {
        "subject": f"{ticket_id}: your request {headline}"[:200],
        "text": "\n".join(text_lines),
        "html": _wrap(
            title=f"Your request on {ticket_id} {headline}",
            intro=("The agent will now carry out the change and you will hear again when it is done."
                   if approved else "Nothing has been changed."),
            body_html=body_html,
            button_label="Open the ticket",
            button_url=ticket_url,
            footer="You are receiving this because you raised the request.",
        ),
    }


def completed_email(
    *, requester_name: str, ticket_id: str, title: str, what_changed: List[str], ticket_url: str
) -> Dict[str, str]:
    first_name = (requester_name or "there").split()[0]
    text_lines = [
        f"Hello {first_name},",
        "",
        f"{ticket_id} is done and has been checked.",
        "",
        f"Request: {title}",
        "",
        "What changed:",
    ] + [f"  - {item}" for item in (what_changed or ["The requested change was applied."])] + ["", ticket_url]

    return {
        "subject": f"{ticket_id}: done — {title}"[:200],
        "text": "\n".join(text_lines),
        "html": _wrap(
            title=f"{ticket_id} is done",
            intro="The change was applied and verified.",
            body_html=f'<p style="margin:0 0 6px;font-size:14px;"><strong>What changed</strong></p>'
                      f'<ul style="margin:0;padding-left:20px;font-size:14px;color:#334155;line-height:1.6;">'
                      f'{_escape_lines(what_changed or ["The requested change was applied."])}</ul>',
            button_label="Open the ticket",
            button_url=ticket_url,
            footer="You are receiving this because you raised the request.",
        ),
    }


def could_not_complete_email(
    *, requester_name: str, ticket_id: str, title: str, reason: str, ticket_url: str
) -> Dict[str, str]:
    """Sent when an approved change was attempted but could not be verified."""
    first_name = (requester_name or "there").split()[0]
    text = "\n".join([
        f"Hello {first_name},",
        "",
        f"{ticket_id} was approved, but the change could not be completed and checked.",
        "",
        f"Request: {title}",
        f"What went wrong: {reason}",
        "",
        "The ticket has been passed to a person to look at. Nothing further will happen automatically.",
        "",
        ticket_url,
    ])
    return {
        "subject": f"{ticket_id}: needs a person to finish it"[:200],
        "text": text,
        "html": _wrap(
            title=f"{ticket_id} could not be completed",
            intro="It was approved, but the change could not be completed and verified, so it has been passed to a person.",
            body_html=f'<p style="margin:0 0 6px;font-size:14px;"><strong>Request</strong><br>{html.escape(title)}</p>'
                      f'<p style="margin:12px 0 6px;font-size:14px;"><strong>What went wrong</strong><br>{html.escape(reason)}</p>',
            button_label="Open the ticket",
            button_url=ticket_url,
            footer="You are receiving this because you raised the request.",
        ),
    }

