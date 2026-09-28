import asyncio
from app.services.memory.episodic_memory_service import episodic_memory_service
from app.services.agents.reporting_agent import reporting_agent

async def test_phase6():
    print("=== Testing Phase 6: Self-Learning Memory & Reporting Agent ===")

    # 1. Record 3 successful trajectories for "Password Reset" in Project_Alpha to trigger Pattern Distillation
    t1 = await episodic_memory_service.record_resolution_trajectory("ALPHA-101", "Project_Alpha", "Password Reset", "User jdoe password reset", ["jdoe@company.com"], ["PATCH_RECORD"])
    print(f"Trajectory 1 Recorded -> Memory Count: {t1['trajectory_count']} | Pattern Distilled: {t1['distillation']['pattern_distilled']}")

    t2 = await episodic_memory_service.record_resolution_trajectory("ALPHA-102", "Project_Alpha", "Password Reset", "User msmith password reset", ["msmith@company.com"], ["PATCH_RECORD"])
    print(f"Trajectory 2 Recorded -> Memory Count: {t2['trajectory_count']} | Pattern Distilled: {t2['distillation']['pattern_distilled']}")

    t3 = await episodic_memory_service.record_resolution_trajectory("ALPHA-103", "Project_Alpha", "Password Reset", "User rbrown password reset", ["rbrown@company.com"], ["PATCH_RECORD"])
    print(f"Trajectory 3 Recorded -> Memory Count: {t3['trajectory_count']} | Pattern Distilled: {t3['distillation']['pattern_distilled']}")

    if t3['distillation']['pattern_distilled']:
        sop = t3['distillation']['sop_template']
        print(f"[DISTILLED SOP TEMPLATE] -> Category: {sop['category']} | Recommended Tier: {sop['tier_recommendation']} | Confidence: {sop['confidence_score']}")

    # 2. Test Reporting Agent Summary Generation & Memory Logging
    exec_results_mock = {
        "status": "success",
        "sf_id": "0058b0000019123AAA",
        "url": "https://alpha-sales-dev-ed.my.salesforce.com/0058b0000019123AAA",
        "results": [
            {"step": 1, "action": "PATCH_RECORD", "object": "User", "status": "success"}
        ]
    }
    
    rep_res = await reporting_agent.generate_and_sync_report(
        ticket_id="ALPHA-104",
        project_id="Project_Alpha",
        category="Password Reset",
        tier="L1",
        execution_results=exec_results_mock,
        extracted_hints=["jdoe@company.com"]
    )

    print(f"\nReporting Agent Output:")
    print(rep_res['report_markdown'])

if __name__ == "__main__":
    asyncio.run(test_phase6())
