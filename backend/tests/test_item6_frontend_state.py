import os
import re
import pytest

FRONTEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "frontend"))
if not os.path.exists(FRONTEND_DIR):
    pytest.skip("Frontend source tree is not mounted in this container/environment", allow_module_level=True)

def test_unreachable_design_pages_removed():
    pages_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "frontend", "src", "pages"))
    brand_page = os.path.join(pages_dir, "BrandAssetsPage.jsx")
    design_page = os.path.join(pages_dir, "DesignSystemPage.jsx")
    assert not os.path.exists(brand_page), "BrandAssetsPage.jsx must be deleted"
    assert not os.path.exists(design_page), "DesignSystemPage.jsx must be deleted"

def test_no_hardcoded_atlassian_domain_in_frontend():
    frontend_src = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "frontend", "src"))
    found = []
    for root, _, files in os.walk(frontend_src):
        for f in files:
            if f.endswith((".js", ".jsx", ".ts", ".tsx")):
                filepath = os.path.join(root, f)
                with open(filepath, "r", encoding="utf-8", errors="ignore") as file_obj:
                    content = file_obj.read()
                    if "forcecloudlabs-team.atlassian.net" in content:
                        found.append(f)
    assert not found, f"Found hardcoded Jira host in files: {found}"

def test_no_hardcoded_admin_api_key_fallback():
    api_service = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "frontend", "src", "services", "apiService.js"))
    with open(api_service, "r", encoding="utf-8") as f:
        content = f.read()
    assert "nexus_admin_key_2026" not in content, "Hardcoded admin fallback API key must be removed"

def test_all_pages_in_app_jsx_wired():
    app_jsx = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "frontend", "src", "App.jsx"))
    with open(app_jsx, "r", encoding="utf-8") as f:
        content = f.read()
    assert "ResolutionHistoryPage" in content
    assert "SpecialistProfilePage" in content
