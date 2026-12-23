import pytest
from app.services.jira_service import jira_service

def test_markdown_to_adf_warning_panel():
    sample_comment = (
        "⚠️ **[TIER 2 (L2) HUMAN PERMISSION REQUIRED]**\n\n"
        "**Project Context:** `KAN`\n"
        "**Security Risk Score:** `2/10` (Medium/High)\n"
        "**Agent Effort Score:** `2/10` (1 Steps)\n\n"
        "⚠️ **Security Warning:** Bulk Data Ingestion / Cycle Plan spreadsheet load requires human review\n\n"
        "📋 **Per-Sheet Dry Run Workload Breakdown (46 total records across 2 sheet(s)):**\n"
        "| Sheet Name | Target SObject | Record Count |\n"
        "| :--- | :--- | :--- |\n"
        "| Cycle_Plan__c | Cycle_Plan__c | 1 |\n"
        "| Cycle_Plan_Target__c | Cycle_Plan_Target__c | 45 |\n\n"
        "👉 *Action Required: Review warning details and grant permission in the Resolution Workspace Pop-Up Modal to initiate Salesforce execution.*"
    )

    adf = jira_service.markdown_to_adf(sample_comment)
    assert adf["type"] == "doc"
    assert adf["version"] == 1
    content = adf["content"]
    assert len(content) >= 5

    # 1. First block must be a native Warning Panel
    panel_block = content[0]
    assert panel_block["type"] == "panel"
    assert panel_block["attrs"]["panelType"] == "warning"
    panel_text = panel_block["content"][0]["content"]
    # Check that brackets were stripped from banner title
    banner_str = "".join(t["text"] for t in panel_text)
    assert "TIER 2 (L2) HUMAN PERMISSION REQUIRED" in banner_str
    assert "[" not in banner_str and "]" not in banner_str

    # 2. Check Project Context paragraph has bold label and code badge
    context_para = [c for c in content if c["type"] == "paragraph" and any("Project Context:" in t.get("text", "") for t in c.get("content", []))]
    assert len(context_para) == 1
    nodes = context_para[0]["content"]
    # Code badge for KAN
    code_node = [n for n in nodes if any(m.get("type") == "code" for m in n.get("marks", []))]
    assert len(code_node) == 1
    assert code_node[0]["text"] == "KAN"

    # 3. Check Table Block is created
    table_block = [c for c in content if c["type"] == "table"]
    assert len(table_block) == 1
    rows = table_block[0]["content"]
    assert len(rows) == 3  # 1 header + 2 data rows
    assert rows[0]["content"][0]["type"] == "tableHeader"
    assert rows[1]["content"][0]["type"] == "tableCell"


def test_markdown_to_adf_success_panel():
    sample_success = (
        "✅ **Tier 1 (L1) Autonomous Resolution Complete & Verified**\n\n"
        "• **Project Context:** `Project_Alpha`\n"
        "• **Target Object:** `Lead`\n"
        "• **Status:** Successfully inserted and verified in Salesforce org."
    )
    adf = jira_service.markdown_to_adf(sample_success)
    assert adf["type"] == "doc"
    assert adf["content"][0]["type"] == "panel"
    assert adf["content"][0]["attrs"]["panelType"] == "success"


def test_markdown_to_adf_bullet_and_ordered_lists():
    sample_lists = (
        "### Action Steps\n"
        "1. First step to take\n"
        "2. Second step to verify\n\n"
        "• Additional note A\n"
        "• Additional note B\n"
    )
    adf = jira_service.markdown_to_adf(sample_lists)
    assert any(b["type"] == "orderedList" for b in adf["content"])
    assert any(b["type"] == "bulletList" for b in adf["content"])


def test_add_comment_mock(monkeypatch):
    import asyncio
    from app.services import jira_service as jira_svc_mod

    posted_requests = []

    class _FakeResponse:
        status_code = 200
        text = "{}"

        def raise_for_status(self):
            return None

        def json(self):
            return {"id": "mock-comment-1", "status": "Added (Mocked HTTP)"}

    class _FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, headers=None, json=None):
            posted_requests.append({"url": url, "json": json})
            return _FakeResponse()

    monkeypatch.setattr(jira_svc_mod.httpx, "AsyncClient", _FakeAsyncClient)
    monkeypatch.setattr(jira_service, "_override_base_url", "https://jira.test.invalid")
    monkeypatch.setattr(jira_service, "_override_email", "test@example.invalid")
    monkeypatch.setattr(jira_service, "_override_token", "fake-jira-token")
    monkeypatch.setattr(jira_service, "_override_auth_type", "basic")

    res = asyncio.run(
        jira_service.add_comment("KAN-18", "⚠️ **TIER 2 (L2) HUMAN PERMISSION REQUIRED**\n\nTesting ADF")
    )
    assert res is not None
    assert "status" in res or "id" in res
    assert len(posted_requests) == 1
    assert posted_requests[0]["url"] == "https://jira.test.invalid/rest/api/3/issue/KAN-18/comment"
    assert posted_requests[0]["json"]["body"]["type"] == "doc"

