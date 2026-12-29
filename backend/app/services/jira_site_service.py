"""
Keeps the tickets of different Jira sites apart.

Ticket ids are issue keys such as KAN-104, so two sites can both have one. Every project records the
site it came from, and only the projects of the site in use are synced, listed or processed. The
others keep their tickets untouched until their site is in use again.
"""
import logging
from typing import Any, Optional
from urllib.parse import urlparse

from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.db_models import Project
from app.services.jira_service import jira_service

logger = logging.getLogger("nexusops.jira_site")


def on_current_site() -> Any:
    """SQL condition for projects that belong to the site in use."""
    return or_(Project.jira_site.is_(None), Project.jira_site == jira_service.site)


def is_on_current_site(project: Project) -> bool:
    return not project.jira_site or project.jira_site == jira_service.site


def webhook_site(issue: Any) -> Optional[str]:
    """The site that sent a webhook, from the issue's own address."""
    link = issue.get("self") if isinstance(issue, dict) else None
    return (urlparse(link).netloc.lower() or None) if isinstance(link, str) else None


async def claim_unlabelled_projects(session: AsyncSession) -> None:
    """Labels projects saved before sites were recorded. Run at startup, before anyone can switch."""
    if not jira_service.is_configured() or not jira_service.site:
        return
    result = await session.execute(
        update(Project).where(Project.jira_site.is_(None)).values(jira_site=jira_service.site)
    )
    await session.commit()
    if result.rowcount:
        logger.info(f"[JiraSite] Labelled {result.rowcount} projects with {jira_service.site}.")


async def ticket_problem(session: AsyncSession, issue_key: str) -> Optional[str]:
    """Explains why a ticket must not be worked on now: it belongs to a different Jira site."""
    key = issue_key.upper().strip().split("-")[0]
    project = (await session.execute(select(Project).where(Project.jira_project_key == key))).scalar_one_or_none()
    if project is None or is_on_current_site(project):
        return None
    return (
        f"{issue_key.upper().strip()} belongs to {project.jira_site}, but the Jira site in use is "
        f"{jira_service.site}. Switch the default Jira site back to work on it."
    )
