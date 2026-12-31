"""Salesforce login addresses. The app's client secret is sent to these, so only Salesforce's own hosts pass."""

import re
from typing import Optional

_LABEL = r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?"
_MY_DOMAIN = re.compile(rf"({_LABEL}(?:\.{_LABEL})?)\.my\.salesforce\.com")
# What an admin may paste: a bare name, or the address of a login, Lightning or Setup page.
_PASTED = re.compile(
    rf"({_LABEL}(?:\.{_LABEL})?)(?:\.my\.salesforce\.com|\.lightning\.force\.com|\.my\.salesforce-setup\.com)?"
)


def my_domain_host(address: Optional[str]) -> Optional[str]:
    """The org's own login host for an address the admin typed, or None when it is not one."""
    text = re.sub(r"^https?://", "", (address or "").strip().lower())
    match = _PASTED.fullmatch(re.split(r"[/?#]", text, maxsplit=1)[0])
    host = f"{match.group(1)}.my.salesforce.com" if match else ""
    return host if _MY_DOMAIN.fullmatch(host) else None


def is_sandbox_host(host: str) -> bool:
    return host == "test.salesforce.com" or host.endswith(".sandbox.my.salesforce.com")


def login_host(environment: str, instance_url: Optional[str] = None) -> str:
    """The org's own host when its saved address is a My Domain one, otherwise Salesforce's general login."""
    host = re.sub(r"^https://", "", (instance_url or "").strip().lower()).rstrip("/")
    if _MY_DOMAIN.fullmatch(host):
        return host
    return "test.salesforce.com" if environment == "sandbox" else "login.salesforce.com"
