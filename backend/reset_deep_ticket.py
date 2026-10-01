import asyncio
import os
import json
import logging

logging.basicConfig(level=logging.INFO)

async def main():
    from app.services.jira_service import jira_service
    from app.services.agent_run_store import agent_run_store, DATA_FILE, _save_to_disk

    target_keys = ["DEEP-2", "DEEP-1"]
    
    for key in target_keys:
        print(f"=== Resetting ticket {key} ===")
        
        # 1. Update Jira status to "In Progress"
        try:
            res = await jira_service.transition_issue(key, "In Progress")
            print(f"Jira transition result for {key}: {res}")
        except Exception as e:
            print(f"Could not transition Jira status for {key}: {e}")

        # 2. Clear agent run store memory & disk
        try:
            agent_run_store.clear_run_for_ticket(key)
            print(f"Cleared agent run store for {key}")
        except Exception as e:
            print(f"Error clearing run store for {key}: {e}")

        jira_service.invalidate_cache(key)

    print("=== All requested DEEP tickets reset successfully ===")

if __name__ == "__main__":
    asyncio.run(main())
