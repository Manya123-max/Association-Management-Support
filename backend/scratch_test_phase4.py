import asyncio
from app.services.agents.identity_access_agent import identity_access_agent
from app.services.agents.data_ops_agent import data_ops_agent
from app.services.agents.schema_admin_agent import schema_admin_agent
from app.services.agents.app_feature_agent import app_feature_agent

async def test_phase4():
    print("=== Testing Phase 4: Specialist Agents Suite ===")

    # 1. Identity & Access Specialist
    res_id = await identity_access_agent.execute_identity_task("reset_password", {"email": "jdoe@company.com"}, "Project_Alpha")
    print(f"Identity Agent (Password Reset): {res_id['message']} | URL: {res_id['url']}")

    res_perm = await identity_access_agent.execute_identity_task("ASSIGN_PERM_SET", {"permission_set": "Sales_Manager"}, "Project_Alpha")
    print(f"Identity Agent (PermSet Assign): {res_perm['message']} | Assignment ID: {res_perm['sf_id']}")

    # 2. Data & Case Operations Specialist
    res_data = await data_ops_agent.execute_data_task("CREATE_RECORD", "Account", {"Name": "Enterprise Client Inc"}, "Project_Beta")
    print(f"Data Ops Agent (Account Create): {res_data['message']} | SF ID: {res_data['sf_id']}")

    res_bulk = await data_ops_agent.execute_data_task("BULK_INSERT", "Lead", {}, "Project_Beta")
    print(f"Data Ops Agent (Bulk Import): {res_bulk['message']} | Batch ID: {res_bulk['batch_id']}")

    # 3. Schema & Admin Specialist
    res_schema = await schema_admin_agent.execute_schema_task("TOOLING_DDL_FIELD", "Account", {"field_name": "VIP_Status__c"}, "Project_Gamma")
    print(f"Schema Admin Agent (Custom Field DDL): {res_schema['message']} | Field ID: {res_schema['sf_id']}")

    # 4. Application Feature & Diagnostic Specialist
    res_app = await app_feature_agent.execute_feature_task("DIAGNOSE_FEATURE", {"feature_flag": "Enable_QMS"}, "Project_Gamma")
    print(f"App Feature Agent (Diagnostics): {res_app['diagnostic_summary']} | Log ID: {res_app['log_id']}")

if __name__ == "__main__":
    asyncio.run(test_phase4())
