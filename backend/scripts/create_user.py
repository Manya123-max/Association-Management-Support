"""
Creates the first console account, or any later one, from the command line.

Run this once after deploying so there is someone who can sign in and invite the rest:

    python scripts/create_user.py --email you@example.com --role admin

The password is read from the terminal and never passed as an argument, so it does not end up
in your shell history or the process list. The role is normally derived from the connected
Salesforce org and Jira account; --role sets an explicit override instead.
"""
import argparse
import asyncio
import getpass
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.services.identity.password import WeakPasswordError  # noqa: E402
from app.services.identity.user_service import RegistrationError, user_service  # noqa: E402


async def main() -> int:
    parser = argparse.ArgumentParser(description="Create a console account.")
    parser.add_argument("--email", required=True)
    parser.add_argument("--name", default=None)
    parser.add_argument("--tenant", default="tenant_default")
    parser.add_argument(
        "--role",
        choices=["viewer", "operator", "approver", "admin"],
        default=None,
        help="Explicit role override. Omit to let the role be derived from the connected systems.",
    )
    args = parser.parse_args()

    password = getpass.getpass("Password: ")
    if password != getpass.getpass("Confirm password: "):
        print("The passwords did not match.")
        return 1

    try:
        user = await user_service.create_user(
            args.email,
            tenant_id=args.tenant,
            password=password,
            full_name=args.name,
            email_verified=True,   # created by whoever controls the server
            role_override=args.role,
        )
    except (RegistrationError, WeakPasswordError) as e:
        print(f"Could not create the account: {e}")
        return 1

    print(f"Created {user['email']} in {user['tenant_id']}.")
    print(f"  effective role : {user['role']}")
    print(f"  derived role   : {user['derived_role']} (from {[s.get('source') for s in user['role_sources']]})")
    if args.role:
        print(f"  override       : {args.role}")
    return 0


if __name__ == "__main__":
    from app.core.tenant_context import DEFAULT_TENANT, use_process_default

    use_process_default(DEFAULT_TENANT)
    raise SystemExit(asyncio.run(main()))
