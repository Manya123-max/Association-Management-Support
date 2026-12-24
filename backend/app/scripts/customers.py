"""
Adds and manages customers. Run it on the server, so that no console account can do this:

    docker exec -it cms_backend python -m app.scripts.customers create --name "Acme Corp" --admin-email pat@acme.com
    docker exec -it cms_backend python -m app.scripts.customers list
    docker exec -it cms_backend python -m app.scripts.customers suspend acme-corp
    docker exec -it cms_backend python -m app.scripts.customers resume acme-corp
"""
import argparse
import asyncio
import secrets
import sys

from app.services.identity.password import WeakPasswordError
from app.services.identity.user_service import RegistrationError
from app.services.identity.workspace_service import workspace_service


def _starting_password() -> str:
    # The policy wants a letter and a digit, which a random string nearly always but not surely has.
    return f"{secrets.token_urlsafe(15)}-a7"


async def run(args: argparse.Namespace) -> None:
    if args.command == "create":
        password = _starting_password()
        made = await workspace_service.create(args.name, args.admin_email, password, args.id, args.admin_name)
        print(f"Created {made['name']} (id: {made['slug']})")
        print(f"  Administrator:     {made['admin_email']}")
        print(f"  Starting password: {password}")
        print("The password is shown only now. They choose their own when they first sign in,")
        print("then connect their Salesforce org and Jira site under Profile > Connected Platforms.")
    elif args.command == "list":
        for w in await workspace_service.list_all():
            state = "" if w["is_active"] else "  SUSPENDED"
            print(f"{w['slug']:<24} {w['name']:<32} {w['people']:>3} people   org: {w['salesforce'] or '-'}{state}")
    else:
        done = await workspace_service.set_active(args.id, args.command == "resume")
        print(f"{done['name']} is now {'active' if done['is_active'] else 'suspended'}.")


def main() -> int:
    parser = argparse.ArgumentParser(prog="customers", description="Add and manage customers.")
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("create", help="add a customer and its first administrator")
    create.add_argument("--name", required=True)
    create.add_argument("--admin-email", required=True)
    create.add_argument("--admin-name")
    create.add_argument("--id", help="short id; made from the name if left out")
    commands.add_parser("list", help="show every customer")
    for name, text in (("suspend", "stop everyone in a customer from signing in"), ("resume", "undo suspend")):
        commands.add_parser(name, help=text).add_argument("id")
    try:
        asyncio.run(run(parser.parse_args()))
        return 0
    except (RegistrationError, WeakPasswordError) as e:
        print(f"Not done: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
