"""
Outgoing email.

Messages are written to the database first and delivered by a background worker, so a mail
server problem can never block ticket processing and nothing is lost without a trace. Every
attempt, failure and send is recorded against the row.
"""
import asyncio
import logging
import smtplib
import ssl
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import formataddr
from typing import Any, Dict, List, Optional

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError

from app.config import settings
from app.db.session import AsyncSessionLocal
from app.models.db_models import EmailOutbox
from app.core.tenant_context import current_tenant, scoped_key, system_scope

logger = logging.getLogger("email_service")

QUEUED, SENDING, SENT, FAILED, SKIPPED = "QUEUED", "SENDING", "SENT", "FAILED", "SKIPPED"
MAX_BACKOFF_MINUTES = 60


def _now() -> datetime:
    return datetime.now(timezone.utc)


def on_behalf_of(name: Optional[str], email: Optional[str]) -> str:
    """
    The sender name to show for mail raised by a person. "(via ...)" makes it plain that the
    platform sent it on their behalf rather than pretending to be them.
    """
    person = (name or "").strip() or (email or "").split("@")[0].replace(".", " ").replace("_", " ").title()
    platform = settings.smtp_from_name or "ResolveNow AI"
    return f"{person} (via {platform})" if person else platform


class EmailService:
    def __init__(self) -> None:
        self._task: Optional[asyncio.Task] = None

    # ------------------------------------------------------------------ queueing

    async def queue(
        self,
        to_email: str,
        subject: str,
        body_text: str,
        *,
        body_html: Optional[str] = None,
        to_name: Optional[str] = None,
        from_name: Optional[str] = None,
        reply_to: Optional[str] = None,
        purpose: Optional[str] = None,
        related_type: Optional[str] = None,
        related_id: Optional[str] = None,
        dedupe_key: Optional[str] = None,
        tenant_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Records a message to send. Never raises: failing to queue mail must not fail the caller."""
        tenant_id = tenant_id or current_tenant()
        address = (to_email or "").strip()
        if not address or "@" not in address:
            logger.warning(f"[Email] Not queueing '{subject}': no usable address.")
            return {"queued": False, "reason": "no_address"}

        if dedupe_key:
            # Keys are built from ticket ids, which other companies can have too.
            dedupe_key = scoped_key(dedupe_key)
        configured = settings.email_ready
        try:
            async with AsyncSessionLocal() as session:
                if dedupe_key:
                    existing = (await session.execute(
                        select(EmailOutbox).where(EmailOutbox.dedupe_key == dedupe_key)
                    )).scalars().first()
                    if existing:
                        return {"queued": False, "reason": "already_queued", "id": existing.id, "status": existing.status}

                row = EmailOutbox(
                    tenant_id=tenant_id,
                    to_email=address,
                    to_name=to_name,
                    from_name=from_name,
                    reply_to=reply_to,
                    subject=subject[:500],
                    body_text=body_text,
                    body_html=body_html,
                    purpose=purpose,
                    related_type=related_type,
                    related_id=related_id,
                    dedupe_key=dedupe_key,
                    # Kept as a record of what would have been sent, rather than delivered late
                    # once someone configures a mail server.
                    status=QUEUED if configured else SKIPPED,
                    last_error=None if configured else "Email delivery is not configured on this server.",
                    next_attempt_at=_now(),
                )
                session.add(row)
                try:
                    await session.commit()
                except IntegrityError:
                    await session.rollback()
                    return {"queued": False, "reason": "already_queued"}
                await session.refresh(row)
                logger.info(f"[Email] Queued '{subject[:60]}' for {address} ({row.status})")
                return {"queued": configured, "id": row.id, "status": row.status}
        except Exception as e:
            logger.error(f"[Email] Could not queue '{subject[:60]}' for {address}: {e}", exc_info=True)
            return {"queued": False, "reason": "error", "error": str(e)}

    # ------------------------------------------------------------------ sending

    def _build_message(self, row: EmailOutbox) -> EmailMessage:
        message = EmailMessage()
        message["Subject"] = row.subject
        # The address must stay the mailbox we are authorised to send from, or the message
        # fails SPF and DKIM alignment and is treated as spoofed. Only the visible name changes.
        message["From"] = formataddr((row.from_name or settings.smtp_from_name or "", settings.smtp_from_email))
        message["To"] = formataddr((row.to_name or "", row.to_email))
        if row.reply_to:
            message["Reply-To"] = row.reply_to
        message["Auto-Submitted"] = "auto-generated"      # keeps out-of-office replies away
        message.set_content(row.body_text)
        if row.body_html:
            message.add_alternative(row.body_html, subtype="html")
        return message

    def _send_blocking(self, message: EmailMessage) -> None:
        """smtplib is synchronous, so this always runs on a worker thread."""
        context = ssl.create_default_context()
        if settings.smtp_use_ssl:
            server = smtplib.SMTP_SSL(
                settings.smtp_host, settings.smtp_port,
                timeout=settings.smtp_timeout_seconds, context=context,
            )
        else:
            server = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=settings.smtp_timeout_seconds)
        try:
            server.ehlo()
            if settings.smtp_use_starttls and not settings.smtp_use_ssl:
                server.starttls(context=context)
                server.ehlo()
            if settings.smtp_username:
                server.login(settings.smtp_username, settings.smtp_password)
            server.send_message(message)
        finally:
            try:
                server.quit()
            except Exception as _exc:
                logger.debug("Non-fatal exception ignored in %s:%s: %s", 'app/services/email_service.py', 152, _exc)

    async def send_pending(self, limit: Optional[int] = None) -> Dict[str, Any]:
        """Attempts delivery of everything that is due. Returns a small summary."""
        if not settings.email_ready:
            return {"sent": 0, "failed": 0, "skipped": True}

        batch = limit or settings.email_batch_size
        sent = failed = 0

        async with AsyncSessionLocal() as session:
            stmt = (
                select(EmailOutbox)
                .where(
                    EmailOutbox.status == QUEUED,
                    or_(EmailOutbox.next_attempt_at.is_(None), EmailOutbox.next_attempt_at <= _now()),
                )
                .order_by(EmailOutbox.created_at)
                .limit(batch)
            )
            rows = (await session.execute(stmt)).scalars().all()

            for row in rows:
                row.attempts = (row.attempts or 0) + 1
                try:
                    await asyncio.to_thread(self._send_blocking, self._build_message(row))
                    row.status = SENT
                    row.sent_at = _now()
                    row.last_error = None
                    sent += 1
                    logger.info(f"[Email] Sent '{row.subject[:60]}' to {row.to_email}")
                except Exception as e:
                    failed += 1
                    row.last_error = str(e)[:2000]
                    if row.attempts >= settings.email_max_attempts:
                        row.status = FAILED
                        logger.error(
                            f"[Email] Giving up on '{row.subject[:60]}' to {row.to_email} "
                            f"after {row.attempts} attempts: {e}"
                        )
                    else:
                        backoff = min(2 ** row.attempts, MAX_BACKOFF_MINUTES)
                        row.next_attempt_at = _now() + timedelta(minutes=backoff)
                        logger.warning(
                            f"[Email] Attempt {row.attempts} failed for {row.to_email} "
                            f"({e}); retrying in {backoff} minutes."
                        )
            await session.commit()

        return {"sent": sent, "failed": failed, "considered": len(rows)}

    async def status_for(self, related_id: str) -> List[Dict[str, Any]]:
        """What was sent, or not, about one thing. Used by the console and by tests."""
        async with AsyncSessionLocal() as session:
            stmt = (
                select(EmailOutbox)
                .where(EmailOutbox.related_id == related_id, EmailOutbox.tenant_id == current_tenant())
                .order_by(EmailOutbox.created_at)
            )
            return [
                {
                    "id": r.id, "to": r.to_email, "subject": r.subject, "status": r.status,
                    "purpose": r.purpose, "attempts": r.attempts, "last_error": r.last_error,
                    "sent_at": r.sent_at.isoformat() if r.sent_at else None,
                }
                for r in (await session.execute(stmt)).scalars().all()
            ]

    # ------------------------------------------------------------------ worker

    async def _worker_loop(self) -> None:
        logger.info(f"[Email] Delivery worker started (every {settings.email_worker_interval_seconds}s).")
        await asyncio.sleep(5)
        while True:
            try:
                with system_scope():
                    await self.send_pending()
            except asyncio.CancelledError:
                logger.info("[Email] Delivery worker cancelled.")
                break
            except Exception as e:
                logger.error(f"[Email] Delivery worker error: {e}", exc_info=True)
            await asyncio.sleep(settings.email_worker_interval_seconds)

    def start_worker(self) -> None:
        if not settings.email_ready:
            logger.info("[Email] Delivery is not configured; the worker will not start.")
            return
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._worker_loop())

    def stop_worker(self) -> None:
        if self._task and not self._task.done():
            self._task.cancel()


email_service = EmailService()
