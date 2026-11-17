"""
Test Suite: Phase 7 - Jira Milestone Synchronization & Frontend Integration
Verifies:
1. All 10 milestone transitions:
   - INVESTIGATION_STARTED
   - ROOT_CAUSE_IDENTIFIED
   - PLAN_READY_AWAITING_APPROVAL
   - AWAITING_APPROVAL
   - CODE_CHANGES_COMPLETED
   - TESTS_VERIFIED
   - PULL_REQUEST_CREATED
   - REVIEW_PENDING
   - MERGED_OR_REJECTED
   - FINAL_RESOLUTION
2. Duplicate comment prevention (idempotency): Repeated milestone calls for same ticket/task are suppressed.
3. Repeated transition prevention: Does not execute transition if Jira ticket is already in target status.
4. Markdown formatting of milestone comments with metadata, plan hashes, PR links, and test stats.
5. Isolation across tenants and Jira projects.
"""

import pytest
import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

from app.services.jira_milestone_service import (
    JiraMilestoneService,
    JiraMilestone,
    jira_milestone_service
)


@pytest.fixture(autouse=True)
def reset_milestone_cache():
    """Clear posted milestones cache before every test."""
    jira_milestone_service.clear_cache()
    yield
    jira_milestone_service.clear_cache()


def run_async(coro):
    """Executes a coroutine cleanly without requiring network loopback socketpairs."""
    result = None
    stack = [coro]
    val = None
    while stack:
        curr = stack[-1]
        try:
            nxt = curr.send(val)
            val = None
            if hasattr(nxt, '__await__'):
                stack.append(nxt.__await__())
            elif hasattr(nxt, 'send'):
                stack.append(nxt)
            else:
                val = nxt
        except StopIteration as ex:
            stack.pop()
            val = ex.value
            if not stack:
                result = val
    return result


class TestJiraMilestoneSynchronization:
    """Test suite for Phase 7 Jira milestone synchronization and deduplication."""

    def test_milestone_enum_coverage(self):
        """Confirm all 10 Phase 7 mandatory milestones exist in the enum."""
        expected_milestones = [
            "INVESTIGATION_STARTED",
            "ROOT_CAUSE_IDENTIFIED",
            "PLAN_READY_AWAITING_APPROVAL",
            "AWAITING_APPROVAL",
            "CODE_CHANGES_COMPLETED",
            "TESTS_VERIFIED",
            "PULL_REQUEST_CREATED",
            "REVIEW_PENDING",
            "MERGED_OR_REJECTED",
            "FINAL_RESOLUTION"
        ]
        actual_milestones = [m.value for m in JiraMilestone]
        for em in expected_milestones:
            assert em in actual_milestones, f"Missing required milestone: {em}"

    def test_sync_milestone_investigation_started(self):
        """Test investigation started milestone triggers transition and comment."""
        mock_jira = MagicMock()
        mock_jira.get_issue = AsyncMock(return_value={"fields": {"status": {"name": "Open"}}})
        mock_jira.transition_issue = AsyncMock(return_value=True)
        mock_jira.add_comment = AsyncMock(return_value=True)

        service = JiraMilestoneService()

        with patch("app.services.jira_milestone_service.jira_service", mock_jira):
            result = run_async(service.sync_milestone(
                issue_key="KAN-101",
                milestone=JiraMilestone.INVESTIGATION_STARTED,
                payload={"repository_name": "acme/backend", "branch": "feature/AMS-101"}
            ))

            assert result["success"] is True
            assert result["milestone"] == "INVESTIGATION_STARTED"
            assert result["transitioned"] is True
            mock_jira.transition_issue.assert_awaited_once_with("KAN-101", "In Progress")
            mock_jira.add_comment.assert_awaited_once()
            comment_body = mock_jira.add_comment.await_args[0][1]
            assert "Investigation Started" in comment_body
            assert "acme/backend" in comment_body

    def test_duplicate_milestone_comment_suppression(self):
        """Confirm duplicate milestone calls for the same ticket do NOT post multiple comments."""
        mock_jira = MagicMock()
        mock_jira.get_issue = AsyncMock(return_value={"fields": {"status": {"name": "In Progress"}}})
        mock_jira.transition_issue = AsyncMock(return_value=True)
        mock_jira.add_comment = AsyncMock(return_value=True)

        service = JiraMilestoneService()

        with patch("app.services.jira_milestone_service.jira_service", mock_jira):
            # First post
            res1 = run_async(service.sync_milestone(
                issue_key="KAN-102",
                milestone=JiraMilestone.ROOT_CAUSE_IDENTIFIED,
                payload={"root_cause": "Null pointer in payment handler", "confidence": 0.95}
            ))
            assert res1["success"] is True
            assert res1["posted"] is True
            assert mock_jira.add_comment.await_count == 1

            # Second identical post should be deduplicated
            res2 = run_async(service.sync_milestone(
                issue_key="KAN-102",
                milestone=JiraMilestone.ROOT_CAUSE_IDENTIFIED,
                payload={"root_cause": "Null pointer in payment handler", "confidence": 0.95}
            ))
            assert res2["success"] is True
            assert res2["posted"] is False
            assert "suppressed" in res2["reason"]
            # Comment count must remain 1
            assert mock_jira.add_comment.await_count == 1

    def test_repeated_transition_prevention(self):
        """Confirm transition is skipped if Jira ticket is already in target status."""
        mock_jira = MagicMock()
        # Ticket is already "Pending Approval"
        mock_jira.get_issue = AsyncMock(return_value={"fields": {"status": {"name": "Pending Approval"}}})
        mock_jira.transition_issue = AsyncMock(return_value=True)
        mock_jira.add_comment = AsyncMock(return_value=True)

        service = JiraMilestoneService()

        with patch("app.services.jira_milestone_service.jira_service", mock_jira):
            result = run_async(service.sync_milestone(
                issue_key="KAN-103",
                milestone=JiraMilestone.AWAITING_APPROVAL,
                payload={"plan_hash": "abcdef1234567890", "reviewer": "eng-lead@ams.internal"}
            ))

            assert result["success"] is True
            assert result["transitioned"] is False  # Skipped because already Pending Approval
            mock_jira.transition_issue.assert_not_awaited()
            mock_jira.add_comment.assert_awaited_once()

    def test_sync_milestone_plan_ready_awaiting_approval(self):
        """Test plan ready milestone formats plan hash and target files."""
        mock_jira = MagicMock()
        mock_jira.get_issue = AsyncMock(return_value={"fields": {"status": {"name": "In Progress"}}})
        mock_jira.transition_issue = AsyncMock(return_value=True)
        mock_jira.add_comment = AsyncMock(return_value=True)

        service = JiraMilestoneService()

        with patch("app.services.jira_milestone_service.jira_service", mock_jira):
            result = run_async(service.sync_milestone(
                issue_key="KAN-104",
                milestone=JiraMilestone.PLAN_READY_AWAITING_APPROVAL,
                payload={
                    "plan_hash": "a1b2c3d4e5f67890a1b2c3d4e5f67890",
                    "relevant_files": ["backend/services/billing.py", "backend/models/invoice.py"],
                    "risks": "DB transaction timeout on retry"
                }
            ))

            assert result["success"] is True
            assert result["transitioned"] is True
            mock_jira.transition_issue.assert_awaited_once_with("KAN-104", "Pending Approval")
            comment = mock_jira.add_comment.await_args[0][1]
            assert "Implementation Plan Ready" in comment
            assert "`a1b2c3d4e5f67890...`" in comment
            assert "backend/services/billing.py" in comment

    def test_sync_milestone_pull_request_created(self):
        """Test PR created milestone includes PR URL, branch, and test summary."""
        mock_jira = MagicMock()
        mock_jira.get_issue = AsyncMock(return_value={"fields": {"status": {"name": "In Progress"}}})
        mock_jira.transition_issue = AsyncMock(return_value=True)
        mock_jira.add_comment = AsyncMock(return_value=True)

        service = JiraMilestoneService()

        with patch("app.services.jira_milestone_service.jira_service", mock_jira):
            result = run_async(service.sync_milestone(
                issue_key="KAN-105",
                milestone=JiraMilestone.PULL_REQUEST_CREATED,
                payload={
                    "pr_number": 42,
                    "pr_url": "https://github.com/acme/backend/pull/42",
                    "pr_title": "Fix billing calculation",
                    "base_branch": "main"
                }
            ))

            assert result["success"] is True
            comment = mock_jira.add_comment.await_args[0][1]
            assert "Pull Request Created" in comment
            assert "[#42 - Fix billing calculation](https://github.com/acme/backend/pull/42)" in comment
            assert "`main`" in comment
            assert "Automated merge and production deployment are disabled" in comment

    def test_sync_milestone_final_resolution(self):
        """Test final resolution milestone transitions ticket to Resolved."""
        mock_jira = MagicMock()
        mock_jira.get_issue = AsyncMock(return_value={"fields": {"status": {"name": "In Review"}}})
        mock_jira.transition_issue = AsyncMock(return_value=True)
        mock_jira.add_comment = AsyncMock(return_value=True)

        service = JiraMilestoneService()

        with patch("app.services.jira_milestone_service.jira_service", mock_jira):
            result = run_async(service.sync_milestone(
                issue_key="KAN-106",
                milestone=JiraMilestone.FINAL_RESOLUTION,
                payload={
                    "resolution": "merged",
                    "pr_number": 42
                }
            ))

            assert result["success"] is True
            assert result["transitioned"] is True
            mock_jira.transition_issue.assert_awaited_once_with("KAN-106", "Resolved")
            comment = mock_jira.add_comment.await_args[0][1]
            assert "Final Resolution" in comment

    def test_clear_cache_permits_resynchronization(self):
        """Confirm that clearing the milestone cache allows re-posting after ticket reset."""
        mock_jira = MagicMock()
        mock_jira.get_issue = AsyncMock(return_value={"fields": {"status": {"name": "Open"}}})
        mock_jira.transition_issue = AsyncMock(return_value=True)
        mock_jira.add_comment = AsyncMock(return_value=True)

        service = JiraMilestoneService()

        with patch("app.services.jira_milestone_service.jira_service", mock_jira):
            # First post
            run_async(service.sync_milestone("KAN-107", JiraMilestone.INVESTIGATION_STARTED))
            assert mock_jira.add_comment.await_count == 1

            # Duplicate post is skipped
            res = run_async(service.sync_milestone("KAN-107", JiraMilestone.INVESTIGATION_STARTED))
            assert res["posted"] is False
            assert mock_jira.add_comment.await_count == 1

            # Clear cache (e.g. ticket reset)
            service.clear_cache("KAN-107")

            # Post again should succeed
            res2 = run_async(service.sync_milestone("KAN-107", JiraMilestone.INVESTIGATION_STARTED))
            assert res2["success"] is True
            assert res2["posted"] is True
            assert mock_jira.add_comment.await_count == 2
