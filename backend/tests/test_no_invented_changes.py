"""
The agent must never put a made-up change in front of an approver.

A ticket that reports a problem is investigated read-only; a ticket the rules cannot spell out goes
to the planner; and an approval request says exactly what would change.
"""
import asyncio
import importlib
from types import SimpleNamespace

import pytest

from app.config import settings
from app.models.access_request import AccessRequest
from app.services import problem_diagnosis_service as diag
from app.services.agents.ticket_classifier import (
    asks_to_create, is_explicit_case_intent, reports_a_problem, ticket_classifier)
from app.services.claude_agent_service import claude_agent_service
from app.services.llm_resilience import LLMUnavailableError

# The package exports the agent under the same name as its module.
coord = importlib.import_module("app.services.agents.coordinator_agent")


def classify(summary, description=""):
    return asyncio.run(ticket_classifier.classify({"key": "T-1", "fields": {"summary": summary, "description": description}}))


@pytest.mark.parametrize("summary, description", [
    ("Not able to view the contacts tab under the Service app", "The user can open contact records."),
    ("User is not able to update the case record", ""),
    ("Account page won't load for Priya", ""),
    ("Opportunity stage field is not showing", ""),
    ("Cannot create a case", "The New button is missing."),
    ("Leads disappeared from the menu", ""),
    ("Question about Accounts", "The record can't be opened by Omar."),
])
def test_a_reported_problem_gets_no_plan(summary, description):
    res = classify(summary, description)
    assert res.needs_diagnosis and res.proposed_plan == []


@pytest.mark.parametrize("summary", [
    "Something about the user", "Question on the Opportunity", "Team lead is on holiday",
    "Update the Account", "Update Account named Acme", "Reactivate user Dana", "Add a custom field",
])
def test_an_unclear_request_goes_to_the_planner_with_no_steps(summary):
    res = classify(summary)
    assert res.needs_plan and res.proposed_plan == [] and res.tier == "L2"


def test_requests_are_still_recognised():
    assert classify("Create Opportunity for the Acme renewal").needs_plan
    contact = classify("Create Contact record linked to existing Account")
    assert contact.target_objects == ["Contact"] and not contact.needs_diagnosis
    patch = classify("Update Account named Acme", "Phone: 555-0100")
    assert patch.proposed_plan[0].payload["update_fields"] == {"Phone": "555-0100"}


def test_a_request_that_mentions_what_fails_today_is_still_a_request():
    assert not reports_a_problem("Grant Rating edit access to Lee", "I am unable to edit the field")
    assert reports_a_problem("Rating field", "I am unable to edit the field")


def test_mentioning_an_object_is_not_asking_for_one():
    assert asks_to_create("Please add a new Equipment Order for the lab", "Equipment_Order__c")
    assert not asks_to_create("The user has a question about an account", "User")
    assert is_explicit_case_intent("Please create a case for Acme")
    assert not is_explicit_case_intent("Unable to create a case")


def test_without_a_model_no_names_are_invented(monkeypatch):
    monkeypatch.setattr(claude_agent_service, "_get_async_client", lambda: None)
    for text in ("Create a custom object", "Add field to the page", "The user has a question about an account"):
        res = asyncio.run(claude_agent_service.run_react_agent_loop("T-1", text, ""))
        assert not res["success"] and res["proposed_plan"] == []


def test_a_planner_that_proposes_nothing_gets_no_substitute(monkeypatch):
    class Client:
        def __init__(self, reply): self.messages = SimpleNamespace(create=reply)

    async def talks(**_): return SimpleNamespace(stop_reason="end_turn", content=[])
    async def fails(**_): raise RuntimeError("down")
    async def declines(**_):
        return SimpleNamespace(stop_reason="tool_use", content=[SimpleNamespace(
            type="tool_use", id="1", name="decline_plan", input={"reason": "No amount given.", "reports_problem": False})])

    def run(reply):
        monkeypatch.setattr(claude_agent_service, "_get_async_client", lambda: Client(reply))
        return asyncio.run(claude_agent_service.run_react_agent_loop("T-1", "Create a case and a custom object X__c", ""))

    assert run(talks)["status"] == "blocked"
    assert run(fails)["retryable"] is True
    assert run(declines)["error"] == "No amount given."


# ---- what the approver reads

def test_approval_text_says_what_would_change():
    text = coord.CoordinatorAgent._describe_steps([
        {"action": "CREATE_RECORD", "object_name": "User", "payload": {"Name": "Tab missing", "project_id": "P"}},
        {"action": "POST_AUDIT_LOG", "object_name": "JiraIssue", "payload": {}},
    ])
    assert text == 'Create a new User record: Name = "Tab missing".'
    several = coord.CoordinatorAgent._describe_steps(
        [{"action": "UPDATE_RECORD", "target_object": "Account", "payload": {"fields_to_update": {"Phone": "1"}, "Phone": "1"}}] * 14)
    assert several.startswith('1. Change an existing Account record: Phone = "1".') and "2 more steps" in several


# ---- the investigation

def tool(name, **data):
    return SimpleNamespace(type="tool_use", id=name, name=name, input=data)


@pytest.fixture
def org(monkeypatch):
    """Scripted model turns, and an org that answers every SELECT with one row."""
    ran, turns = [], []

    async def call_llm(step, **kwargs):
        turn = turns.pop(0)
        if isinstance(turn, Exception):
            raise turn
        return SimpleNamespace(content=turn, stop_reason="tool_use")

    monkeypatch.setattr(diag, "call_llm", call_llm)
    monkeypatch.setattr(diag.salesforce_service, "connect", lambda *a, **k: True)
    monkeypatch.setattr(diag.salesforce_service, "_exec_sf", lambda fn: ran.append(1) or {"totalSize": 1, "records": [{"Id": "1"}]})
    return SimpleNamespace(turns=turns, ran=ran, go=lambda: asyncio.run(
        diag.problem_diagnosis_service.diagnose("T-1", "Tab missing", "")))


FOUND = dict(outcome="cause_found", summary="The tab is off.", evidence=[{"query_number": 1, "shows": "Off"}], fix_steps=["Turn it on."])


def test_a_supported_cause_is_reported(org):
    org.turns += [[tool("query", soql="SELECT Id FROM User")], [tool("report_diagnosis", **FOUND)], [tool("verdict", supported=True)]]
    res = org.go()
    assert res.outcome == "cause_found" and res.fix_steps == ["Turn it on."]
    comment = diag.format_comment(res)
    assert "Turn it on." in comment and "Nothing has been changed" in comment


def test_a_cause_that_cites_no_real_query_is_not_reported_as_found(org):
    org.turns += [[tool("report_diagnosis", **FOUND)], [tool("report_diagnosis", **FOUND)]]
    res = org.go()
    assert res.outcome == "cause_not_found" and res.fix_steps == []


@pytest.mark.parametrize("verdict", [[tool("verdict", supported=False, objection="No.")], []])
def test_a_cause_the_second_check_does_not_support_is_only_possible(org, verdict):
    report = [tool("report_diagnosis", **FOUND)]
    org.turns += [[tool("query", soql="SELECT Id FROM User")], report, verdict, report, verdict]
    res = org.go()
    assert res.outcome == "cause_not_found" and "could not be confirmed" in res.summary


def test_only_select_reaches_the_org(org):
    for soql in ("DELETE FROM User", "", "UPDATE x"):
        assert "error" in diag._run_query(soql, False)
    assert "error" in diag._describe("User/../../x", False)
    assert org.ran == []


def test_it_stops_at_the_turn_limit(org, monkeypatch):
    monkeypatch.setattr(settings, "diagnosis_max_turns", 3)
    org.turns += [[tool("query", soql="SELECT Id FROM User")]] * 3
    assert org.go().outcome == "cause_not_found" and org.turns == []


# ---- the ticket flow

@pytest.fixture
def flow(monkeypatch):
    log = SimpleNamespace(comments=[], moves=[], staged=[], runs=[])
    ticket = {"key": "T-1", "fields": {"summary": "Tab missing", "description": "", "status": {"name": "Backlog"}}}

    async def get_issue(*a, **k): return ticket
    async def none(*a, **k): return None
    async def subtasks(*a, **k): return []
    async def comment(key, text): log.comments.append(text)
    async def move(key, status): log.moves.append(status)
    async def extract(*a, **k): return AccessRequest(family=log.family)

    log.family, log.ticket = "problem_report", ticket
    monkeypatch.setattr(coord.jira_service, "get_issue", get_issue)
    monkeypatch.setattr(coord.jira_service, "get_subtasks", subtasks)
    monkeypatch.setattr(coord.jira_service, "add_comment", comment)
    monkeypatch.setattr(coord.jira_service, "transition_issue", move)
    monkeypatch.setattr(coord.access_extractor_service, "extract_async", extract)
    monkeypatch.setattr(coord.agent_run_store, "get_pending_plan", none)
    for name in ("start_run", "update_step", "fail_run", "fallback_run"):
        monkeypatch.setattr(coord.agent_run_store, name, lambda *a, _n=name, **k: log.runs.append(_n) or "R1")
    monkeypatch.setattr(coord.notification_service, "add_notification", lambda **k: None)
    from app.services.approval_store import approval_store
    monkeypatch.setattr(approval_store, "get_pending_plan", lambda *a, **k: None)
    monkeypatch.setattr(approval_store, "stage_pending_plan", lambda key, plan: log.staged.append(plan) or "hash")
    log.go = lambda: asyncio.run(coord.coordinator_agent.coordinate_ticket("T-1"))
    return log


def answers(monkeypatch, result):
    async def diagnose(*a):
        if isinstance(result, Exception):
            raise result
        return result
    monkeypatch.setattr(diag.problem_diagnosis_service, "diagnose", diagnose)


def test_a_problem_ticket_gets_the_cause_and_no_approval_request(flow, monkeypatch):
    answers(monkeypatch, diag.Diagnosis(**FOUND))
    res = flow.go()
    assert res["status"] == "needs_human" and res["diagnosis"]["outcome"] == "cause_found"
    assert flow.staged == [] and flow.moves == ["Needs Human"] and "The tab is off." in flow.comments[0]


def test_nothing_is_posted_when_the_model_is_unreachable(flow, monkeypatch):
    answers(monkeypatch, LLMUnavailableError("down"))
    assert flow.go()["status"] == "retry_later"
    assert flow.comments == [] and flow.moves == [] and flow.staged == []


def test_a_request_is_staged_with_the_planners_values(flow, monkeypatch):
    flow.family = "other"
    flow.ticket["fields"].update(summary="Create Opportunity for Acme", description="Amount 500")
    asked = []

    async def plan(*a):
        return {"success": True, "proposed_plan": [{"action": "CREATE_RECORD", "target_object": "Opportunity", "payload": {"Amount": 500}}]}
    async def route(**k):
        asked.append(k["action_summary"])
        return {"routed": True}
    async def save(*a, **k): return None
    monkeypatch.setattr(claude_agent_service, "run_react_agent_loop", plan)
    monkeypatch.setattr(coord.coordinator_agent, "_route_approval_request", route)
    monkeypatch.setattr(coord.agent_run_store, "save_pending_plan", save)
    monkeypatch.setattr(coord.jira_service, "update_status", save)
    assert flow.go()["requires_approval"] is True
    assert flow.staged[0]["operations"][0]["payload"] == {"Amount": 500}
    assert asked == ['Create a new Opportunity record: Amount = "500".']


def test_a_declined_plan_asks_the_requester(flow, monkeypatch):
    flow.family = "other"
    flow.ticket["fields"].update(summary="Create Opportunity for Acme")

    async def plan(*a): return {"success": False, "error": "Which amount?", "proposed_plan": []}
    monkeypatch.setattr(claude_agent_service, "run_react_agent_loop", plan)
    assert flow.go()["status"] == "needs_info"
    assert "Which amount?" in flow.comments[0] and flow.staged == []


def test_the_scheduler_recognises_every_handover_comment():
    from app.services.access_comment_service import access_comment_service
    texts = [diag.format_comment(diag.Diagnosis(outcome=o, summary="s")) for o in ("cause_found", "cause_not_found", "not_a_problem")]
    texts.append(access_comment_service.format_needs_info_comment([], ["x"]))
    for text in texts:
        assert any(m in text.upper() for m in diag.HANDED_OVER_MARKERS)
