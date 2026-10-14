import asyncio
import sys
from pathlib import Path

# Add backend to path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from app.db.session import AsyncSessionLocal
from app.services.project_context_service import project_context_service

def test_config_overlay_resolution():
    print("--- [TEST 1/2] Folder-backed Project Config Overlay (DEEP) ---")
    cfg_deep = project_context_service.get_project_config("DEEP")
    assert cfg_deep["jira_project_key"] == "DEEP"
    assert cfg_deep["vector_namespace"] == "project_deephealth_kb"
    print(f"  [OK] Successfully resolved DEEP project config: {cfg_deep['salesforce_org']}")
    print("  [PASSED] Local folder config merged with DB overlay.\n")

def test_folderless_discovered_project_config():
    print("--- [TEST 2/2] Discovered Project Without Local Folder (NRUC) ---")
    cfg_nruc = project_context_service.get_project_config("NRUC")
    assert cfg_nruc["jira_project_key"] == "NRUC"
    assert "salesforce_org" in cfg_nruc
    assert "security_policies" in cfg_nruc
    print(f"  [OK] Successfully resolved NRUC (folderless) project config: {cfg_nruc['salesforce_org']}")
    print("  [PASSED] Projects without local folders operate cleanly.\n")

def main():
    test_config_overlay_resolution()
    test_folderless_discovered_project_config()
    print("[SUCCESS] SLICE 6 VERIFICATION PASSED SUCCESSFULLY!")

if __name__ == "__main__":
    main()
