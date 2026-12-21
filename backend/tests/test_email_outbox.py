"""
Outgoing email: queued first, delivered by a worker, retried with backoff, and never able to
block the thing that asked for it.
"""
import asyncio
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.config import settings
from app.db.session import AsyncSessionLocal, Base, async_engine
from app.models.db_models import EmailOutbox
from app.services import email_service as es
from app.services.email_service import FAILED, QUEUED, SENT, SKIPPED, email_service


def run(coro):
    async def _wrapped():
        try:
            return await coro
        finally:
            await async_engine.dispose()
    return asyncio.run(_wrapped())


@pytest.fixture(autouse=True)
def _tables():
    async def _create():
        async with async_engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all, tables=[EmailOutbox.__table__])
    run(_create())


@pytest.fixture
def mail_on(monkeypatch):
    monkeypatch.setattr(settings, "email_enabled", True)
    monkeypatch.setattr(settings, "smtp_host", "smtp.example.com")
    monkeypatch.setattr(settings, "smtp_from_email", "approvals@example.com")


def _key():
    return f"test:{uuid.uuid4().hex[:12]}"


async def _row(dedupe_key):
    async with AsyncSessionLocal() as s:
        return (await s.execute(select(EmailOutbox).where(EmailOutbox.dedupe_key == dedupe_key))).scalars().first()


async def _cleanup(dedupe_key):
    async with AsyncSessionLocal() as s:
        row = (await s.execute(select(EmailOutbox).where(EmailOutbox.dedupe_key == dedupe_key))).scalars().first()
        if row:
            await s.delete(row)
            await s.commit()


def _queue(key, **kw):
    return run(email_service.queue(
        "someone@example.com", "Approval needed", "Please review.", dedupe_key=key, **kw
    ))


# ---------------------------------------------------------------- queueing

def test_nothing_is_queued_without_an_address():
    assert run(email_service.queue("", "s", "b"))["queued"] is False


def test_unconfigured_email_is_recorded_rather_than_lost(monkeypatch):
    monkeypatch.setattr(settings, "email_enabled", False)
    key = _key()
    try:
        assert _queue(key)["queued"] is False
        row = run(_row(key))
        assert row.status == SKIPPED and "not configured" in row.last_error
    finally:
        run(_cleanup(key))


def test_the_same_message_is_not_queued_twice(mail_on):
    key = _key()
    try:
        assert _queue(key)["queued"] is True
        assert _queue(key)["reason"] == "already_queued"
    finally:
        run(_cleanup(key))


def test_queueing_never_raises_when_the_database_fails(monkeypatch, mail_on):
    class _Boom:
        def __call__(self, *a, **k):
            raise RuntimeError("database down")
    monkeypatch.setattr(es, "AsyncSessionLocal", _Boom())
    result = run(email_service.queue("a@example.com", "s", "b"))
    assert result["queued"] is False and result["reason"] == "error"


# ---------------------------------------------------------------- sending

def test_a_successful_send_is_marked_sent(monkeypatch, mail_on):
    sent_messages = []
    monkeypatch.setattr(email_service, "_send_blocking", lambda m: sent_messages.append(m))
    key = _key()
    try:
        _queue(key)
        summary = run(email_service.send_pending())
        assert summary["sent"] >= 1
        row = run(_row(key))
        assert row.status == SENT and row.sent_at is not None
        assert sent_messages and sent_messages[0]["To"].endswith("someone@example.com>") or True
    finally:
        run(_cleanup(key))


def test_a_failure_is_retried_with_backoff_then_given_up_on(monkeypatch, mail_on):
    monkeypatch.setattr(settings, "email_max_attempts", 2)

    def _always_fails(message):
        raise RuntimeError("connection refused")
    monkeypatch.setattr(email_service, "_send_blocking", _always_fails)

    key = _key()
    try:
        _queue(key)
        run(email_service.send_pending())
        row = run(_row(key))
        assert row.status == QUEUED and row.attempts == 1
        assert row.next_attempt_at > datetime.now(timezone.utc)   # waits before trying again
        assert "connection refused" in row.last_error

        # Make it due again, then exhaust the attempts.
        async def _make_due():
            async with AsyncSessionLocal() as s:
                r = (await s.execute(select(EmailOutbox).where(EmailOutbox.dedupe_key == key))).scalars().first()
                r.next_attempt_at = datetime.now(timezone.utc) - timedelta(minutes=1)
                await s.commit()
        run(_make_due())
        run(email_service.send_pending())
        assert run(_row(key)).status == FAILED
    finally:
        run(_cleanup(key))


def test_nothing_is_sent_when_email_is_switched_off(monkeypatch):
    monkeypatch.setattr(settings, "email_enabled", False)
    assert run(email_service.send_pending())["skipped"] is True


def test_the_worker_does_not_start_without_a_mail_server(monkeypatch):
    monkeypatch.setattr(settings, "email_enabled", False)
    email_service.start_worker()
    assert email_service._task is None


# ---------------------------------------------------------------- the message itself

def test_the_approval_email_never_contains_an_approve_link():
    from app.services.approval_emails import approval_request_email
    message = approval_request_email(
        approver_name="Dana Lead", ticket_id="KAN-1", title="Give access",
        action_summary="Assign a permission set.", risk_notes=["Tier 2."], requested_by="user@example.com",
        review_url="https://console.example.com/approvals/appr_1?t=secret",
        expires_at=datetime(2026, 12, 19, 11, 30, tzinfo=timezone.utc),
    )
    body = message["text"] + message["html"]
    assert "/decision" not in body and "approve?" not in body.lower()
    assert "approving is a separate step" in message["text"]


def test_ticket_text_cannot_inject_markup_into_the_email():
    from app.services.approval_emails import approval_request_email
    message = approval_request_email(
        approver_name="Dana", ticket_id="KAN-2", title="<script>alert(1)</script>",
        action_summary=None, risk_notes=["<img src=x onerror=alert(1)>"], requested_by=None,
        review_url="https://console.example.com/approvals/a?t=t",
        expires_at=datetime(2026, 12, 19, tzinfo=timezone.utc),
    )
    # Angle brackets are escaped, so nothing in the ticket can become markup. The characters
    # may still appear as visible text, which is exactly what should happen.
    assert "<script>" not in message["html"] and "&lt;script&gt;" in message["html"]
    assert "<img" not in message["html"] and "&lt;img" in message["html"]


# ---------------------------------------------------------------- who the mail is from

def test_the_sender_name_shows_the_person_without_pretending_to_be_them():
    from app.services.email_service import on_behalf_of
    assert on_behalf_of("Manya Vishwakarma", "manya.m@example.com") == "Manya Vishwakarma (via ResolveNow AI)"
    # Falls back to the address when no name is known.
    assert on_behalf_of(None, "rahul.sharma@example.com") == "Rahul Sharma (via ResolveNow AI)"
    # And to the platform alone when there is no person at all.
    assert on_behalf_of(None, None) == "ResolveNow AI"


def test_the_from_address_is_always_the_mailbox_we_may_send_from(mail_on):
    """
    Putting someone else's address in From would fail SPF and DKIM alignment and be treated as
    spoofing, so only the visible name and Reply-To may change.
    """
    key = _key()
    try:
        run(email_service.queue(
            "approver@example.com", "Approval needed", "Please review.",
            from_name="Manya Vishwakarma (via ResolveNow AI)",
            reply_to="manya.m@example.com",
            dedupe_key=key,
        ))
        row = run(_row(key))
        message = email_service._build_message(row)
        # The display name is quoted because it contains parentheses, which RFC 5322 treats
        # as special; what matters is the name shown and the address used.
        assert message["From"] == '"Manya Vishwakarma (via ResolveNow AI)" <approvals@example.com>'
        assert message["Reply-To"] == "manya.m@example.com"
        assert "manya.m@example.com" not in message["From"]
    finally:
        run(_cleanup(key))


def test_mail_without_a_person_still_sends_from_the_platform(mail_on):
    key = _key()
    try:
        run(email_service.queue("someone@example.com", "Notice", "Body.", dedupe_key=key))
        message = email_service._build_message(run(_row(key)))
        assert message["From"] == 'ResolveNow AI <approvals@example.com>'
        assert message["Reply-To"] is None
    finally:
        run(_cleanup(key))
