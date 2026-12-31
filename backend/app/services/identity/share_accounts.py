"""
Copies the accounts already on this installation to the shared accounts database. Run it once, on the
installation whose accounts everyone should use, after setting SHARED_ACCOUNTS_DATABASE_URL:

    python -m app.services.identity.share_accounts --dry-run
    python -m app.services.identity.share_accounts

An address that is already shared is left as it is. Accounts created later are shared automatically.
"""
import argparse
import asyncio
import sys
from typing import List, Optional

from sqlalchemy import select

from app.core.tenant_context import system_scope
from app.db.session import AsyncSessionLocal
from app.models.db_models import Tenant, User
from app.services.identity.shared_accounts_service import AlreadyShared, SharedAccountsUnavailable, shared_accounts


async def share_existing(dry_run: bool = False) -> List[str]:
    """One line per account, saying what happened to it."""
    with system_scope():
        async with AsyncSessionLocal() as session:
            people = (
                await session.execute(select(User, Tenant).join(Tenant, Tenant.id == User.tenant_id).order_by(User.email))
            ).all()
    already = {row["email"] for row in await shared_accounts.fetch()}
    lines = []
    for user, company in people:
        result = "already shared" if user.email.lower() in already else "would be shared" if dry_run else "shared"
        if result == "shared":
            try:
                await shared_accounts.add(user, company)
            except AlreadyShared:
                result = "already shared"
        lines.append(f"{user.email} ({company.name}, {user.role}): {result}")
    return lines


def _main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Copy this installation's accounts to the shared accounts database.")
    parser.add_argument("--dry-run", action="store_true", help="List the accounts without copying them")
    args = parser.parse_args(argv)
    if not shared_accounts.enabled:
        print("SHARED_ACCOUNTS_DATABASE_URL is not set, so there is nowhere to share accounts to.", file=sys.stderr)
        return 1
    try:
        lines = asyncio.run(share_existing(args.dry_run))
    except SharedAccountsUnavailable:
        print("The shared accounts database cannot be reached. Check SHARED_ACCOUNTS_DATABASE_URL.", file=sys.stderr)
        return 1
    print("\n".join(lines) or "There are no accounts here.")
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
