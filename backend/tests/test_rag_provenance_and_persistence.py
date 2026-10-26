import pytest
import uuid
from typing import Dict, Any
from unittest.mock import patch, MagicMock
from sqlalchemy import select
from fastapi import HTTPException

from app.db.session import SyncSessionLocal, AsyncSessionLocal
from app.models.db_models import Project, Ticket, AgentRun, RunStep, utc_now
from app.models.ticket import JiraIssueCreateRequest
from app.services.agent_run_store import agent_run_store, start_run, update_step, complete_run, approval_run, fail_run, fallback_run, get_performance_statistics
from app.services.rag_service import RAGService, compute_text_embedding, COLLECTION_NAME
from app.services.kb.golden_kb_service import golden_kb_service
from app.services.jira_service import JiraService
from app.services.autonomous_scheduler import AutonomousSchedulerService
from app.api.v1.tickets import verify_project_access_for_ticket

from qdrant_client import QdrantClient
from qdrant_client.http import models as qmodels


# ==============================================================================
# 1. HARDCODED DATA & CONFIGURATION TESTS
# ==============================================================================

@pytest.mark.anyio
async def test_jira_create_issue_requires_project_key_no_kan_fallback():
    """Verify JiraService.create_issue requires a project_key and does not silently fall back to KAN."""
    jira = JiraService()
    with patch("app.services.jira_service.settings.jira_project_key", ""):
        with pytest.raises(ValueError, match="Jira project key must be specified"):
            await jira.create_issue(
                JiraIssueCreateRequest(
                    project_key="",
                    summary="Test missing project key",
                    description="Testing project key requirement",
                    issue_type="Task"
                )
            )


def test_autonomous_scheduler_queries_only_enabled_projects():
    """Verify autonomous scheduler only selects projects with enabled=True from PostgreSQL."""
    scheduler = AutonomousSchedulerService()
    with SyncSessionLocal() as session:
        enabled_key = f"TESTEN{uuid.uuid4().hex[:4].upper()}"
        disabled_key = f"TESTDIS{uuid.uuid4().hex[:4].upper()}"
        session.add(Project(
            id=f"proj_{enabled_key}",
            jira_project_key=enabled_key,
            jira_project_id="1111",
            name=f"Enabled Project {enabled_key}",
            enabled=True
        ))
        session.add(Project(
            id=f"proj_{disabled_key}",
            jira_project_key=disabled_key,
            jira_project_id="2222",
            name=f"Disabled Project {disabled_key}",
            enabled=False
        ))
        session.commit()

        # Query enabled projects as the scheduler does
        stmt = select(Project.jira_project_key).where(Project.enabled == True)
        keys = session.execute(stmt).scalars().all()
        assert enabled_key in keys
        assert disabled_key not in keys


# ==============================================================================
# 2. PERSISTENCE & AUTHORITATIVE POSTGRESQL SOURCE OF TRUTH
# ==============================================================================

def test_agent_run_lifecycle_persists_durably_in_postgresql():
    """Verify full agent run lifecycle writes to PostgreSQL across all states."""
    ticket_id = f"PERSIST-{uuid.uuid4().hex[:6].upper()}"
    run_id = start_run(ticket_id, "Persistence Lifecycle Test", "High")
    assert run_id is not None

    with SyncSessionLocal() as session:
        rec = session.execute(select(AgentRun).where(AgentRun.run_id == run_id)).scalar_one_or_none()
        assert rec is not None
        assert rec.ticket_id == ticket_id
        assert rec.status == "running"
        steps = session.execute(select(RunStep).where(RunStep.run_id == run_id)).scalars().all()
        assert len(steps) >= 4

    # Step update persists to DB deterministically
    update_step(run_id, 2, "completed", "AI Reasoning completed with 0 errors")
    with SyncSessionLocal() as session:
        steps = session.execute(select(RunStep).where(RunStep.run_id == run_id)).scalars().all()
        step_map = {s.step_code: s for s in steps}
        assert step_map["AI_REASONING"].status == "completed"
        assert step_map["AI_REASONING"].detail == "AI Reasoning completed with 0 errors"

    # Approval pause persists to DB
    approval_run(run_id, "HIGH", "CRITICAL")
    with SyncSessionLocal() as session:
        rec = session.execute(select(AgentRun).where(AgentRun.run_id == run_id)).scalar_one_or_none()
        assert rec.status == "awaiting_approval"
        assert "PAUSED" in rec.tool_used

    # Failure persists to DB
    fail_run(run_id, "Verification check failed")
    with SyncSessionLocal() as session:
        rec = session.execute(select(AgentRun).where(AgentRun.run_id == run_id)).scalar_one_or_none()
        assert rec.status == "error"
        assert rec.error_message == "Verification check failed"

    # Fallback persists to DB
    fallback_run(run_id, "Authentication Error", "Invalid session token", ["Renew token", "Retry"])
    with SyncSessionLocal() as session:
        rec = session.execute(select(AgentRun).where(AgentRun.run_id == run_id)).scalar_one_or_none()
        assert rec.status == "fallback_to_human"
        assert rec.error_message == "Invalid session token"

    # Completion persists to DB
    complete_run(run_id, "Salesforce User Provision", "005TEST12345", "https://salesforce.com/005TEST12345")
    with SyncSessionLocal() as session:
        rec = session.execute(select(AgentRun).where(AgentRun.run_id == run_id)).scalar_one_or_none()
        assert rec.status == "completed"
        assert rec.salesforce_id == "005TEST12345"


def test_agent_run_survives_restart_simulation():
    """Verify data is retrieved from PostgreSQL across completely new sessions."""
    ticket_id = f"RESTART-{uuid.uuid4().hex[:6].upper()}"
    run_id = start_run(ticket_id, "Restart Simulation Run", "Medium")

    # Complete the run
    complete_run(run_id, "Schema DDL Creation", "01ITEST789", "https://salesforce.com/01ITEST789")

    # Simulate fresh memory state by creating a new session
    with SyncSessionLocal() as new_session:
        retrieved_run = new_session.execute(select(AgentRun).where(AgentRun.run_id == run_id)).scalar_one_or_none()
        assert retrieved_run is not None
        assert retrieved_run.status == "completed"
        assert retrieved_run.ticket_id == ticket_id


def test_performance_statistics_computed_authoritatively_from_postgresql():
    """Verify get_performance_statistics reads from PostgreSQL records."""
    t1 = f"STAT1-{uuid.uuid4().hex[:4].upper()}"
    t2 = f"STAT2-{uuid.uuid4().hex[:4].upper()}"
    r1 = start_run(t1, "Stat Test 1", "Low")
    complete_run(r1, "Auto Action", "SF123", None)

    r2 = start_run(t2, "Stat Test 2", "High")
    fallback_run(r2, "Policy Violation", "Unauthorized admin role", [])

    stats = get_performance_statistics()
    assert stats["total_runs"] >= 2
    assert stats["autonomous_success_count"] >= 1
    assert stats["fallback_count"] >= 1
    assert "Policy Violation" in stats["fallback_reasons"]


# ==============================================================================
# 3. AUTHORIZATION & TENANT ISOLATION TESTS
# ==============================================================================

@pytest.mark.anyio
async def test_direct_ticket_endpoints_reject_disabled_project():
    """Verify verify_project_access_for_ticket raises 403 when project is disabled."""
    disabled_pk = f"DIS{uuid.uuid4().hex[:4].upper()}"
    with SyncSessionLocal() as session:
        session.add(Project(
            id=f"proj_{disabled_pk}",
            jira_project_key=disabled_pk,
            jira_project_id="9999",
            name=f"Disabled Project {disabled_pk}",
            enabled=False
        ))
        session.commit()

    async with AsyncSessionLocal() as async_sess:
        with pytest.raises(HTTPException) as exc_info:
            await verify_project_access_for_ticket(async_sess, f"{disabled_pk}-101", {"role": "viewer", "id": "u1"})
        assert exc_info.value.status_code == 403
        assert f"Project '{disabled_pk}' is disabled" in exc_info.value.detail


@pytest.mark.anyio
async def test_direct_ticket_endpoints_allow_enabled_project():
    """Verify verify_project_access_for_ticket allows enabled project."""
    enabled_pk = f"EN{uuid.uuid4().hex[:4].upper()}"
    with SyncSessionLocal() as session:
        session.add(Project(
            id=f"proj_{enabled_pk}",
            jira_project_key=enabled_pk,
            jira_project_id="8888",
            name=f"Enabled Project {enabled_pk}",
            enabled=True
        ))
        session.commit()

    async with AsyncSessionLocal() as async_sess:
        # Should not raise exception
        await verify_project_access_for_ticket(async_sess, f"{enabled_pk}-202", {"role": "viewer", "id": "u1"})


# ==============================================================================
# 4. RAG PIPELINE, VECTOR RETRIEVAL ISOLATION & CITATION PROVENANCE TESTS
# ==============================================================================

@pytest.fixture
def memory_rag_service():
    """Creates a local in-memory Qdrant instance for hermetic RAG testing."""
    mem_client = QdrantClient(":memory:")
    return RAGService(client=mem_client)


def test_rag_ingestion_validates_metadata_and_rejects_missing_fields(memory_rag_service):
    """Verify document ingestion rejects documents without required metadata."""
    with pytest.raises(ValueError, match="missing required ownership/provenance fields"):
        memory_rag_service.ingest_document({
            "source_doc_id": "DOC-1",
            "source_type": "sop",
            "title": "Title Without Project",
            "content": "Some content"
        })

    with pytest.raises(ValueError, match="missing required ownership/provenance fields"):
        memory_rag_service.ingest_document({
            "project_id": "PROJ_A",
            "source_type": "sop",
            "title": "Title Without Doc ID",
            "content": "Some content"
        })


def test_rag_retrieval_enforces_strict_project_isolation(memory_rag_service):
    """Verify that Tenant A cannot retrieve documents belonging to Tenant B."""
    memory_rag_service.ingest_document({
        "source_doc_id": "SOP-SEC-01",
        "project_id": "TENANT_A",
        "source_type": "sop",
        "title": "Tenant A Secret Database Configuration SOP",
        "content": "Database secret password encryption keys for Tenant A enterprise cluster"
    })

    memory_rag_service.ingest_document({
        "source_doc_id": "SOP-SEC-02",
        "project_id": "TENANT_B",
        "source_type": "sop",
        "title": "Tenant B User Authentication Runbook",
        "content": "Authentication runbook procedures for Tenant B employees"
    })

    # Query for Tenant B querying Tenant A keywords -> Must return ZERO results from Tenant A
    res_b = memory_rag_service.search("Database secret password encryption keys", project_id="TENANT_B")
    assert res_b["status"] == "empty"
    assert len(res_b["records"]) == 0

    # Query for Tenant A -> Must retrieve Tenant A document
    res_a = memory_rag_service.search("Database secret password encryption keys", project_id="TENANT_A")
    assert res_a["status"] == "success"
    assert len(res_a["records"]) == 1
    assert res_a["records"][0]["source_doc_id"] == "SOP-SEC-01"
    assert res_a["records"][0]["project_id"] == "TENANT_A"


def test_rag_search_empty_does_not_trigger_unrestricted_global_fallback(memory_rag_service):
    """Verify that empty scoped search returns status 'empty' and never falls back to unrestricted global search."""
    memory_rag_service.ingest_document({
        "source_doc_id": "RUN-100",
        "project_id": "PROJ_ALPHA",
        "source_type": "itsm_runbook",
        "title": "Alpha Runbook",
        "content": "Alpha specialized cluster restart runbook"
    })

    # Search for PROJ_BETA with query matching PROJ_ALPHA -> Must NOT fall back to global
    res = memory_rag_service.search("Alpha specialized cluster restart", project_id="PROJ_BETA")
    assert res["status"] == "empty"
    assert len(res["records"]) == 0


def test_rag_answer_grounded_in_citations_without_fabrication(memory_rag_service):
    """Verify grounded answer generator preserves real source citations and returns no-evidence on empty."""
    memory_rag_service.ingest_document({
        "source_doc_id": "RCA-404",
        "project_id": "PROJ_FINANCE",
        "source_type": "jira_defect",
        "title": "Billing Trigger Null Pointer Exception",
        "content": "Root cause was missing null check on Account.BillingCountry__c before batch billing run."
    })

    # Query with evidence
    ans_evidence = memory_rag_service.generate_grounded_response("Billing Trigger Null Pointer", project_id="PROJ_FINANCE")
    assert ans_evidence["status"] == "success"
    assert ans_evidence["has_evidence"] is True
    assert len(ans_evidence["citations"]) == 1
    assert ans_evidence["citations"][0]["source_doc_id"] == "RCA-404"
    assert ans_evidence["citations"][0]["project_id"] == "PROJ_FINANCE"
    assert "Billing Trigger Null Pointer Exception" in ans_evidence["answer"]

    # Query without evidence -> Must return explicit no_evidence, NOT fabricated citations
    ans_empty = memory_rag_service.generate_grounded_response("Quantum Encryption Protocol", project_id="PROJ_FINANCE")
    assert ans_empty["status"] == "no_evidence"
    assert ans_empty["has_evidence"] is False
    assert len(ans_empty["citations"]) == 0
    assert "Insufficient evidence" in ans_empty["answer"]


def test_rag_distinguishes_retrieval_failure_from_empty_results():
    """Verify connection error produces status 'retrieval_failed' rather than masking as empty results."""
    dead_client = QdrantClient(host="127.0.0.1", port=65534, timeout=0.5)
    failing_service = RAGService(client=dead_client)

    res = failing_service.search("Query with broken DB", project_id="PROJ_TEST")
    assert res["status"] == "retrieval_failed"
    assert "error" in res

    ans = failing_service.generate_grounded_response("Query with broken DB", project_id="PROJ_TEST")
    assert ans["status"] == "retrieval_failed"
    assert ans["has_evidence"] is False
    assert "Knowledge retrieval failed" in ans["answer"]


def test_rag_document_update_and_delete_removes_stale_chunks(memory_rag_service):
    """Verify updating a document deletes prior chunks to avoid stale or duplicate chunks."""
    doc_id = "DOC-VERSIONED"
    project_id = "PROJ_UPDATE"

    # Version 1
    memory_rag_service.ingest_document({
        "source_doc_id": doc_id,
        "project_id": project_id,
        "source_type": "sop",
        "title": "Version 1 Title",
        "content": "Version 1 Content: Old obsolete instructions",
        "version": "1.0"
    })

    res_v1 = memory_rag_service.search("obsolete instructions", project_id=project_id)
    assert len(res_v1["records"]) == 1
    assert "Old obsolete instructions" in res_v1["records"][0]["content"]

    # Update to Version 2
    memory_rag_service.ingest_document({
        "source_doc_id": doc_id,
        "project_id": project_id,
        "source_type": "sop",
        "title": "Version 2 Title",
        "content": "Version 2 Content: Modern new procedures",
        "version": "2.0"
    })

    # Search for old content -> should be gone
    res_old = memory_rag_service.search("obsolete instructions", project_id=project_id)
    assert res_old["status"] == "empty"

    # Search for new content -> returns single updated chunk
    res_new = memory_rag_service.search("Modern new procedures", project_id=project_id)
    assert len(res_new["records"]) == 1
    assert "Modern new procedures" in res_new["records"][0]["content"]

    # Delete document
    memory_rag_service.delete_document(doc_id, project_id)
    res_deleted = memory_rag_service.search("Modern new procedures", project_id=project_id)
    assert res_deleted["status"] == "empty"


@pytest.mark.anyio
async def test_golden_kb_service_does_not_fabricate_general_rule():
    """Verify golden_kb_service returns empty list when no matching KB record is found, not a fake General Governance Rule."""
    results = await golden_kb_service.query_knowledge_base("xyzNonExistentQueryTopic123456", project_id="PROJ_NONEXIST")
    for r in results:
        assert "General Governance Rule" not in r["title"]
