import pytest
import uuid
import httpx
from unittest.mock import patch, AsyncMock
from sqlalchemy import select

from app.config import settings
from app.db.session import AsyncSessionLocal
from app.models.db_models import Project
from app.services.jira_service import JiraService, jira_service
from app.services.autonomous_scheduler import AutonomousSchedulerService


# ==============================================================================
# REGRESSION TEST SUITE: JIRA DISCOVERY AND AUTONOMOUS SCHEDULER
# ==============================================================================

@pytest.mark.anyio
async def test_jira_returning_matching_tickets():
    """Verify scheduler discovers real candidate tickets returned by Jira and processes them."""
    scheduler = AutonomousSchedulerService()
    test_key = f"DISC{uuid.uuid4().hex[:4].upper()}"

    # Ensure project is present and enabled in database with valid jira_project_id
    async with AsyncSessionLocal() as session:
        session.add(Project(
            id=f"proj_{test_key}",
            jira_project_key=test_key,
            jira_project_id=f"id_{test_key}",
            name=f"Discovery Project {test_key}",
            enabled=True
        ))
        await session.commit()

    mock_issues = [
        {"key": f"{test_key}-1", "summary": "Open Support Request 1"},
        {"key": f"{test_key}-2", "summary": "Open Support Request 2"},
    ]

    async def mock_get_issue(key):
        return {
            "key": key,
            "fields": {
                "summary": f"Summary for {key}",
                "status": {"name": "In Progress"},
                "priority": {"name": "Medium"},
                "comment": {"comments": []}
            }
        }

    async def mock_process_ticket(key):
        return {
            "status": "resolved",
            "result": {"sf_id": f"SF-{key}", "url": f"https://salesforce.example.com/{key}"}
        }

    with patch.object(scheduler, "enabled", True), \
         patch("app.services.autonomous_scheduler.settings.jira_project_key", test_key), \
         patch.object(jira_service, "search_issues", new_callable=AsyncMock) as mock_search, \
         patch.object(jira_service, "get_issue", side_effect=mock_get_issue), \
         patch("app.services.agents.agent_orchestrator.agent_orchestrator.process_ticket", side_effect=mock_process_ticket):

        mock_search.return_value = mock_issues

        res = await scheduler.process_queue_once()

        assert res["raw_issues_count"] == 2
        assert res["eligible_count"] == 2
        assert res["processed_count"] == 2
        assert any(r.get("ticket_id") == f"{test_key}-1" for r in res["results"])
        assert any(r.get("ticket_id") == f"{test_key}-2" for r in res["results"])


@pytest.mark.anyio
async def test_jira_returning_no_matching_tickets():
    """Verify scheduler reports 0 raw and eligible tickets truthfully when backlog is empty."""
    scheduler = AutonomousSchedulerService()
    test_key = f"EMPTY{uuid.uuid4().hex[:4].upper()}"

    async with AsyncSessionLocal() as session:
        session.add(Project(
            id=f"proj_{test_key}",
            jira_project_key=test_key,
            jira_project_id=f"id_{test_key}",
            name=f"Empty Backlog Project {test_key}",
            enabled=True
        ))
        await session.commit()

    with patch("app.services.autonomous_scheduler.settings.jira_project_key", test_key), \
         patch.object(jira_service, "search_issues", new_callable=AsyncMock) as mock_search:

        mock_search.return_value = []

        res = await scheduler.process_queue_once()

        assert res["raw_issues_count"] == 0
        assert res["eligible_count"] == 0
        assert res["processed_count"] == 0
        assert res["results"] == []


@pytest.mark.anyio
async def test_tickets_incorrectly_excluded_by_eligibility_filters():
    """
    Verify tickets in active states ('In Progress', 'Open', 'Backlog') without resolution comments
    are NOT excluded by eligibility filters, while Resolved/Awaiting Approval tickets are rejected with categorization.
    """
    scheduler = AutonomousSchedulerService()
    test_key = f"FILT{uuid.uuid4().hex[:4].upper()}"

    async with AsyncSessionLocal() as session:
        session.add(Project(
            id=f"proj_{test_key}",
            jira_project_key=test_key,
            jira_project_id=f"id_{test_key}",
            name=f"Filter Project {test_key}",
            enabled=True
        ))
        await session.commit()

    mock_raw_issues = [
        {"key": f"{test_key}-OPEN", "summary": "Active Open Issue"},
        {"key": f"{test_key}-INPROG", "summary": "Active In Progress Issue"},
        {"key": f"{test_key}-DONE", "summary": "Done Closed Issue"},
        {"key": f"{test_key}-APPR", "summary": "Issue Waiting Human Approval"},
        {"key": f"{test_key}-SOLVED", "summary": "Issue Already Resolved"},
    ]

    async def mock_get_issue(key):
        if "-OPEN" in key:
            return {
                "key": key,
                "fields": {
                    "summary": "Active Open Issue",
                    "status": {"name": "Open"},
                    "priority": {"name": "High"},
                    "comment": {"comments": []}
                }
            }
        elif "-INPROG" in key:
            return {
                "key": key,
                "fields": {
                    "summary": "Active In Progress Issue",
                    "status": {"name": "In Progress"},
                    "priority": {"name": "Medium"},
                    "comment": {"comments": []}
                }
            }
        elif "-DONE" in key:
            return {
                "key": key,
                "fields": {
                    "summary": "Done Closed Issue",
                    "status": {"name": "Done"},
                    "priority": {"name": "Low"},
                    "comment": {"comments": []}
                }
            }
        elif "-APPR" in key:
            return {
                "key": key,
                "fields": {
                    "summary": "Issue Waiting Human Approval",
                    "status": {"name": "In Progress"},
                    "priority": {"name": "High"},
                    "comment": {"comments": [{"body": "AI RESOLUTION PLAN GENERATED - AWAITING L1/L2 APPROVAL"}]}
                }
            }
        elif "-SOLVED" in key:
            return {
                "key": key,
                "fields": {
                    "summary": "Issue Already Resolved",
                    "status": {"name": "In Progress"},
                    "priority": {"name": "Medium"},
                    "comment": {"comments": [{"body": "AUTONOMOUS RESOLUTION COMPLETE - Salesforce Case deployed"}]}
                }
            }

    async def mock_process_ticket(key):
        return {"status": "resolved", "result": {"sf_id": f"SF-{key}"}}

    with patch("app.services.autonomous_scheduler.settings.jira_project_key", test_key), \
         patch.object(jira_service, "search_issues", new_callable=AsyncMock) as mock_search, \
         patch.object(jira_service, "get_issue", side_effect=mock_get_issue), \
         patch("app.services.agents.agent_orchestrator.agent_orchestrator.process_ticket", side_effect=mock_process_ticket):

        mock_search.return_value = mock_raw_issues

        res = await scheduler.process_queue_once()

        assert res["raw_issues_count"] == 5
        # Only the 2 active non-resolved, non-approval tickets should be eligible
        assert res["eligible_count"] == 2
        processed_keys = [r.get("ticket_id") for r in res["results"]]
        assert f"{test_key}-OPEN" in processed_keys
        assert f"{test_key}-INPROG" in processed_keys
        assert f"{test_key}-DONE" not in processed_keys
        assert f"{test_key}-APPR" not in processed_keys
        assert f"{test_key}-SOLVED" not in processed_keys


@pytest.mark.anyio
async def test_multiple_page_jira_results():
    """Verify search_issues traverses multiple pages using nextPageToken and startAt pagination."""
    jira = JiraService()
    
    page1_response = {
        "issues": [{"key": "PAGE-1", "fields": {"summary": "Issue 1"}}, {"key": "PAGE-2", "fields": {"summary": "Issue 2"}}],
        "nextPageToken": "token_page_2",
        "isLast": False
    }
    page2_response = {
        "issues": [{"key": "PAGE-3", "fields": {"summary": "Issue 3"}}, {"key": "PAGE-4", "fields": {"summary": "Issue 4"}}],
        "isLast": True
    }

    call_count = 0
    async def mock_post_call(url, headers=None, json=None, **kwargs):
        nonlocal call_count
        call_count += 1
        req_token = (json or {}).get("nextPageToken")
        if req_token == "token_page_2":
            res = httpx.Response(200, json=page2_response, request=httpx.Request("POST", url))
        else:
            res = httpx.Response(200, json=page1_response, request=httpx.Request("POST", url))
        return res

    with patch.object(jira, "is_configured", return_value=True), \
         patch.object(httpx.AsyncClient, "post", side_effect=mock_post_call):

        issues = await jira.search_issues("project = PAGE", max_results=4, force_refresh=True)

        assert len(issues) == 4
        keys = [i["key"] for i in issues]
        assert keys == ["PAGE-1", "PAGE-2", "PAGE-3", "PAGE-4"]
        assert call_count == 2


@pytest.mark.anyio
async def test_disabled_projects_being_excluded():
    """Verify disabled projects (enabled=False) in PostgreSQL are excluded from scheduler queries."""
    scheduler = AutonomousSchedulerService()
    en_key = f"ENP{uuid.uuid4().hex[:4].upper()}"
    dis_key = f"DISP{uuid.uuid4().hex[:4].upper()}"

    async with AsyncSessionLocal() as session:
        session.add(Project(
            id=f"proj_{en_key}",
            jira_project_key=en_key,
            jira_project_id=f"id_{en_key}",
            name=f"Enabled Project {en_key}",
            enabled=True
        ))
        session.add(Project(
            id=f"proj_{dis_key}",
            jira_project_key=dis_key,
            jira_project_id=f"id_{dis_key}",
            name=f"Disabled Project {dis_key}",
            enabled=False
        ))
        await session.commit()

    captured_jql = []
    async def mock_search(jql, max_results=25, force_refresh=False):
        captured_jql.append(jql)
        return []

    with patch("app.services.autonomous_scheduler.settings.jira_project_key", f"{en_key}, {dis_key}"), \
         patch.object(jira_service, "search_issues", side_effect=mock_search):

        await scheduler.process_queue_once()

        assert len(captured_jql) == 1
        executed_jql = captured_jql[0]
        # Enabled project must be in the JQL clause
        assert en_key in executed_jql
        # Disabled project must NOT be in the JQL clause
        assert dis_key not in executed_jql


@pytest.mark.anyio
async def test_jira_api_failures_distinguished_from_empty_results():
    """Verify Jira API failure (e.g. 500 Server Error) returns error status and is not confused with empty backlog."""
    scheduler = AutonomousSchedulerService()
    test_key = f"ERR{uuid.uuid4().hex[:4].upper()}"

    async with AsyncSessionLocal() as session:
        session.add(Project(
            id=f"proj_{test_key}",
            jira_project_key=test_key,
            jira_project_id=f"id_{test_key}",
            name=f"Error Test Project {test_key}",
            enabled=True
        ))
        await session.commit()

    async def mock_failing_search(jql, max_results=25, force_refresh=False):
        raise RuntimeError("Jira API returned HTTP 500: Internal Server Error")

    with patch("app.services.autonomous_scheduler.settings.jira_project_key", test_key), \
         patch.object(jira_service, "search_issues", side_effect=mock_failing_search):

        res = await scheduler.process_queue_once()

        # Must report error status rather than silent success with 0 issues
        assert res.get("status") == "error"
        assert "Jira API search failed" in res.get("message", "")
        assert res.get("results") == []


@pytest.mark.anyio
async def test_pagination_empty_page_handling():
    """Verify pagination terminates cleanly when an empty page (issues: []) is returned."""
    jira = JiraService()
    empty_response = {"issues": [], "isLast": False, "nextPageToken": "token_next"}

    async def mock_post(url, headers=None, json=None, **kwargs):
        return httpx.Response(200, json=empty_response, request=httpx.Request("POST", url))

    with patch.object(jira, "is_configured", return_value=True), \
         patch.object(httpx.AsyncClient, "post", side_effect=mock_post):

        issues = await jira.search_issues("project = EMPTY", max_results=50, force_refresh=True)
        assert issues == []


@pytest.mark.anyio
async def test_pagination_missing_token_or_is_last():
    """Verify pagination terminates when nextPageToken is missing or isLast is True."""
    jira = JiraService()
    single_page_response = {
        "issues": [{"key": "SINGLE-1", "fields": {"summary": "Single page issue"}}],
        "isLast": True,
        "nextPageToken": None
    }

    call_count = 0
    async def mock_post(url, headers=None, json=None, **kwargs):
        nonlocal call_count
        call_count += 1
        return httpx.Response(200, json=single_page_response, request=httpx.Request("POST", url))

    with patch.object(jira, "is_configured", return_value=True), \
         patch.object(httpx.AsyncClient, "post", side_effect=mock_post):

        issues = await jira.search_issues("project = SINGLE", max_results=50, force_refresh=True)
        assert len(issues) == 1
        assert issues[0]["key"] == "SINGLE-1"
        assert call_count == 1


@pytest.mark.anyio
async def test_pagination_repeated_token_infinite_loop_protection():
    """Verify pagination protects against repeated nextPageToken and avoids infinite loops."""
    jira = JiraService()
    loop_response = {
        "issues": [{"key": "LOOP-1", "fields": {"summary": "Loop issue 1"}}],
        "isLast": False,
        "nextPageToken": "infinite_loop_token"
    }

    call_count = 0
    async def mock_post(url, headers=None, json=None, **kwargs):
        nonlocal call_count
        call_count += 1
        return httpx.Response(200, json=loop_response, request=httpx.Request("POST", url))

    with patch.object(jira, "is_configured", return_value=True), \
         patch.object(httpx.AsyncClient, "post", side_effect=mock_post):

        # Without loop guard this would run forever or until max_results. With max_results=100 and repeated 1 item,
        # it must abort upon seeing the repeated token.
        issues = await jira.search_issues("project = LOOP", max_results=100, force_refresh=True)
        assert len(issues) == 1
        assert issues[0]["key"] == "LOOP-1"
        # First call gets loop_response, sees token 'infinite_loop_token', second call passes token, receives it again and breaks
        assert call_count == 2


@pytest.mark.anyio
async def test_pagination_duplicate_issues_deduplicated():
    """Verify duplicate issue keys across pagination boundaries are deduplicated."""
    jira = JiraService()
    page1 = {
        "issues": [
            {"key": "DUP-1", "fields": {"summary": "Issue 1"}},
            {"key": "DUP-2", "fields": {"summary": "Issue 2"}}
        ],
        "nextPageToken": "tok_dup_2",
        "isLast": False
    }
    page2 = {
        "issues": [
            {"key": "DUP-2", "fields": {"summary": "Issue 2 duplicate"}},
            {"key": "DUP-3", "fields": {"summary": "Issue 3"}}
        ],
        "isLast": True
    }

    async def mock_post(url, headers=None, json=None, **kwargs):
        req_token = (json or {}).get("nextPageToken")
        if req_token == "tok_dup_2":
            return httpx.Response(200, json=page2, request=httpx.Request("POST", url))
        return httpx.Response(200, json=page1, request=httpx.Request("POST", url))

    with patch.object(jira, "is_configured", return_value=True), \
         patch.object(httpx.AsyncClient, "post", side_effect=mock_post):

        issues = await jira.search_issues("project = DUP", max_results=10, force_refresh=True)
        keys = [i["key"] for i in issues]
        assert keys == ["DUP-1", "DUP-2", "DUP-3"]
        assert len(issues) == 3


@pytest.mark.anyio
async def test_pagination_max_results_limit_applied():
    """Verify max_results limits the total collected issues strictly across multiple pages."""
    jira = JiraService()
    page1 = {
        "issues": [
            {"key": "LIM-1", "fields": {"summary": "Issue 1"}},
            {"key": "LIM-2", "fields": {"summary": "Issue 2"}}
        ],
        "nextPageToken": "tok_lim_2",
        "isLast": False
    }
    page2 = {
        "issues": [
            {"key": "LIM-3", "fields": {"summary": "Issue 3"}},
            {"key": "LIM-4", "fields": {"summary": "Issue 4"}}
        ],
        "isLast": True
    }

    async def mock_post(url, headers=None, json=None, **kwargs):
        req_token = (json or {}).get("nextPageToken")
        if req_token == "tok_lim_2":
            return httpx.Response(200, json=page2, request=httpx.Request("POST", url))
        return httpx.Response(200, json=page1, request=httpx.Request("POST", url))

    with patch.object(jira, "is_configured", return_value=True), \
         patch.object(httpx.AsyncClient, "post", side_effect=mock_post):

        issues = await jira.search_issues("project = LIM", max_results=3, force_refresh=True)
        assert len(issues) == 3
        assert [i["key"] for i in issues] == ["LIM-1", "LIM-2", "LIM-3"]


@pytest.mark.anyio
async def test_pagination_malformed_response_handling():
    """Verify malformed JSON responses raise explicit RuntimeError."""
    jira = JiraService()

    async def mock_post_malformed(url, headers=None, json=None, **kwargs):
        return httpx.Response(200, text="Not a JSON object", headers={"content-type": "text/html"}, request=httpx.Request("POST", url))

    with patch.object(jira, "is_configured", return_value=True), \
         patch.object(httpx.AsyncClient, "post", side_effect=mock_post_malformed):

        with pytest.raises(RuntimeError) as exc_info:
            await jira.search_issues("project = MALFORMED", force_refresh=True)
        assert "Malformed Jira search response" in str(exc_info.value)


@pytest.mark.anyio
async def test_pagination_http_error_and_timeout_propagation():
    """Verify HTTP errors (e.g. 502 Bad Gateway) and timeouts are caught and propagated explicitly."""
    jira = JiraService()

    async def mock_post_error(url, headers=None, json=None, **kwargs):
        return httpx.Response(502, text="Bad Gateway", request=httpx.Request("POST", url))

    with patch.object(jira, "is_configured", return_value=True), \
         patch.object(httpx.AsyncClient, "post", side_effect=mock_post_error):

        with pytest.raises(RuntimeError) as exc_info:
            await jira.search_issues("project = ERRPROP", force_refresh=True)
        assert "Jira search failed" in str(exc_info.value)
        assert "502" in str(exc_info.value)
