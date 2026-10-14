import asyncio
import sys
from pathlib import Path

# Add backend to path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from app.db.session import AsyncSessionLocal
from app.api.v1.events import broadcast_event, subscriber_queues, get_sync_status

async def test_sse_broadcasting():
    print("--- [TEST 1/2] SSE Event Broadcast Engine ---")
    test_queue = asyncio.Queue()
    subscriber_queues.add(test_queue)

    # Broadcast event
    broadcast_event("ticket_updated", {"ticket_id": "KAN-104", "status": "In Progress"})
    assert test_queue.qsize() == 1

    event_data = await test_queue.get()
    assert "ticket_updated" in event_data
    assert "KAN-104" in event_data
    print(f"  [OK] Successfully broadcasted SSE payload: {event_data}")

    subscriber_queues.discard(test_queue)
    print("  [PASSED] SSE Real-time push stream operating cleanly.\n")

async def test_sync_status_endpoint():
    print("--- [TEST 2/2] Sync Status Banner API ---")
    status_res = await get_sync_status()
    assert "is_connected" in status_res
    assert "discovered_projects_count" in status_res
    print(f"  [OK] Sync Status Banner response: {status_res}")
    print("  [PASSED] Sync status payload verified.\n")

async def main():
    await test_sse_broadcasting()
    await test_sync_status_endpoint()
    print("[SUCCESS] SLICE 5 VERIFICATION PASSED SUCCESSFULLY!")

if __name__ == "__main__":
    asyncio.run(main())
