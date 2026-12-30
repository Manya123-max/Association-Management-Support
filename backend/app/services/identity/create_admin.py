"""
CLI entrypoint to bootstrap the initial console administrator in production
without enabling self-signup or dev auth fallback.

Usage inside the backend container:
    python -m app.services.identity.create_admin --email admin@company.com --full-name "Primary Admin"
"""
import argparse
import asyncio
import getpass
import os
import sys
from typing import Any, Dict, Optional

from app.services.identity.user_service import user_service


async def create_admin_account(
    email: str,
    password: str,
    full_name: str = "Platform Administrator",
    tenant_id: str = "tenant_default",
    require_password_change: bool = True,
) -> Dict[str, Any]:
    return await user_service.create_user(
        email=email,
        tenant_id=tenant_id,
        password=password,
        full_name=full_name,
        email_verified=True,
        invited_by="cli_bootstrap",
        role_override="admin",
        must_change_password=require_password_change,
    )


def _main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Create the initial ResolveNow administrator account.")
    parser.add_argument("--email", required=True, help="Administrator email address")
    parser.add_argument("--full-name", default="Platform Administrator", help="Display name")
    parser.add_argument("--tenant-id", default="tenant_default", help="Tenant identifier")
    parser.add_argument(
        "--no-force-change",
        action="store_true",
        help="Do not require a password reset on first sign-in",
    )
    args = parser.parse_args(argv)

    password = os.environ.get("ADMIN_INITIAL_PASSWORD") or ""
    if not password:
        password = getpass.getpass("Initial admin password (min 12 chars): ")
        confirm = getpass.getpass("Confirm password: ")
        if password != confirm:
            print("Error: passwords do not match.", file=sys.stderr)
            return 1

    created = asyncio.run(
        create_admin_account(
            email=args.email,
            password=password,
            full_name=args.full_name,
            tenant_id=args.tenant_id,
            require_password_change=not args.no_force_change,
        )
    )
    print(f"Created admin user: {created['email']} (id={created['id']}, role={created['role']})")
    return 0


if __name__ == "__main__":
    from app.core.tenant_context import DEFAULT_TENANT, use_process_default

    use_process_default(DEFAULT_TENANT)
    raise SystemExit(_main())
