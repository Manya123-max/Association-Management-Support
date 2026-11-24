import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch, MagicMock

backend_path = str(Path(__file__).resolve().parent.parent)
if backend_path not in sys.path:
    sys.path.insert(0, backend_path)

import pytest
from app.services.job_queue_service import JobQueueService, MAX_TASK_RETRIES


def run_sync(coro):
    """Executes coroutine synchronously for resilient testing across sandbox environments."""
    try:
        return coro.send(None)
    except StopIteration as e:
        return e.value


@pytest.fixture
def queue_service():
    service = JobQueueService()
    # Force in-memory fallback for deterministic isolated unit testing
    service._redis_available = False
    service._redis_client = None
    return service


def test_distributed_idempotency_lock(queue_service):
    """Verifies that ticket execution lock prevents concurrent duplicate executions."""
    ticket_key = "LOCK-TEST-101"

    # First acquisition succeeds
    acq1 = run_sync(queue_service.acquire_ticket_lock(ticket_key))
    assert acq1 is True

    # Concurrent second acquisition on same ticket key is rejected
    acq2 = run_sync(queue_service.acquire_ticket_lock(ticket_key))
    assert acq2 is False

    # Release lock
    run_sync(queue_service.release_ticket_lock(ticket_key))

    # After release, subsequent acquisition succeeds
    acq3 = run_sync(queue_service.acquire_ticket_lock(ticket_key))
    assert acq3 is True

    # Cleanup
    run_sync(queue_service.release_ticket_lock(ticket_key))


def test_duplicate_task_enqueueing_suppression(queue_service):
    """Verifies that enqueueing the same ticket while active suppresses duplicate execution."""
    ticket_key = "QUEUE-DUP-202"

    with patch("app.services.job_queue_service.AsyncSessionLocal") as mock_session_cls:
        mock_session = AsyncMock()
        mock_session_cls.return_value.__aenter__.return_value = mock_session
        mock_result = MagicMock()
        mock_result.scalars.return_value.first.return_value = None
        mock_session.execute.return_value = mock_result

        # First enqueue creates task
        res1 = run_sync(queue_service.enqueue_ticket_resolution(ticket_key, priority="High"))
        assert res1["ticket_key"] == ticket_key
        assert res1.get("duplicate_suppressed") is not True
        assert "task_id" in res1

        # Second enqueue while queued returns existing task with duplicate_suppressed = True
        res2 = run_sync(queue_service.enqueue_ticket_resolution(ticket_key, priority="High"))
        assert res2["task_id"] == res1["task_id"]
        assert res2.get("duplicate_suppressed") is True


def test_task_status_query(queue_service):
    """Verifies querying task status for queued ticket."""
    ticket_key = "STATUS-TEST-303"

    with patch("app.services.job_queue_service.AsyncSessionLocal") as mock_session_cls:
        mock_session = AsyncMock()
        mock_session_cls.return_value.__aenter__.return_value = mock_session
        mock_result = MagicMock()
        mock_result.scalars.return_value.first.return_value = None
        mock_session.execute.return_value = mock_result

        enqueue_res = run_sync(queue_service.enqueue_ticket_resolution(ticket_key))
        task_id = enqueue_res["task_id"]

        status = queue_service.get_task_status(task_id)
        assert status is not None
        assert status["task_id"] == task_id
        assert status["ticket_key"] == ticket_key
        assert status["status"] == "queued"
