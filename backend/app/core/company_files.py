"""Where a company's own files are kept on the server."""
import os

from app.core.tenant_context import current_tenant, is_default_tenant

_DATA_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "data"))


def company_dir(*parts: str) -> str:
    """A folder only the current company's work uses."""
    return os.path.join(_DATA_DIR, "companies", current_tenant(), *parts)


def company_path(shared_path: str) -> str:
    """
    The current company's version of a file.

    The first company keeps the original location, since those files hold its data. Every other
    company gets its own copy, which does not exist until it has written something.
    """
    if is_default_tenant():
        return shared_path
    folder = company_dir()
    os.makedirs(folder, exist_ok=True)
    return os.path.join(folder, os.path.basename(shared_path))
