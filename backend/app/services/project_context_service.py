import json
import logging
from typing import Dict, Any, Optional, List
from pathlib import Path
from app.core.company_files import company_dir
from app.core.tenant_context import PerTenant, is_default_tenant

logger = logging.getLogger("project_context_service")
logger.setLevel(logging.INFO)

class ProjectContextService:
    """
    Multi-Tenant Project Context & Partitioning Engine:
    Maintains strict boundary isolation between different projects/Salesforce orgs.
    Loads project configs, SOPs, custom schemas, security guardrails, and isolated SFDC clients.
    """

    def __init__(self, projects_root_dir: Optional[str] = None):
        if projects_root_dir is None:
            # Default to backend/projects directory relative to backend app
            base_dir = Path(__file__).resolve().parent.parent.parent
            self.projects_dir = base_dir / "projects" if is_default_tenant() else Path(company_dir("projects"))
        else:
            self.projects_dir = Path(projects_root_dir)

        self._projects_cache: Dict[str, Dict[str, Any]] = {}
        self._jira_key_mapping: Dict[str, str] = {}
        self.reload_projects()

    def reload_projects(self) -> None:
        """Scan projects folder and load project_config.json files."""
        self._projects_cache.clear()
        self._jira_key_mapping.clear()

        if not self.projects_dir.exists():
            logger.warning(f"Projects directory {self.projects_dir} does not exist. Creating...")
            self.projects_dir.mkdir(parents=True, exist_ok=True)
            return

        for project_folder in self.projects_dir.iterdir():
            if project_folder.is_dir():
                config_file = project_folder / "project_config.json"
                if config_file.exists():
                    try:
                        with open(config_file, "r", encoding="utf-8") as f:
                            config_data = json.load(f)
                            project_id = config_data.get("project_id", project_folder.name)
                            jira_key = config_data.get("jira_project_key", "").upper()

                            self._projects_cache[project_id] = config_data
                            if jira_key:
                                self._jira_key_mapping[jira_key] = project_id
                            logger.info(f"Loaded project context: {project_id} (Jira Key: {jira_key})")
                    except Exception as e:
                        logger.error(f"Failed to load project config from {config_file}: {e}")

    def resolve_project_id(self, key_or_id: str) -> str:
        """
        Resolves a Jira issue key (e.g. 'KAN-104' -> 'KAN')
        or project key to a valid project_id/jira_project_key.
        """
        if not key_or_id:
            return "KAN"

        clean_str = key_or_id.strip().upper()
        if "-" in clean_str:
            clean_str = clean_str.split("-")[0]

        if clean_str in self._jira_key_mapping:
            return self._jira_key_mapping[clean_str]

        for pid, cfg in self._projects_cache.items():
            if pid.upper() == clean_str or cfg.get("jira_project_key", "").upper() == clean_str:
                return pid

        return clean_str

    def get_project_config(self, project_id_or_key: str) -> Dict[str, Any]:
        """
        Returns the configuration dict for the specified project.
        Reads DB project_config overlay first, merging disk folder fallback if present.
        """
        project_id = self.resolve_project_id(project_id_or_key)
        clean_key = (project_id.split("_")[-1] if "_" in project_id else project_id).upper()

        # 1. Check PostgreSQL DB project_config overlay
        try:
            from app.db.session import SyncSessionLocal
            from app.models.db_models import ProjectConfig
            from sqlalchemy import select

            with SyncSessionLocal() as session:
                stmt = select(ProjectConfig).where(
                    (ProjectConfig.jira_project_key == clean_key) | (ProjectConfig.jira_project_key == project_id)
                )
                db_cfg = session.execute(stmt).scalar_one_or_none()
                if db_cfg:
                    folder_cfg = self._projects_cache.get(project_id, {})
                    merged_sec = dict(folder_cfg.get("security_policies", {}))
                    merged_sec.update(db_cfg.security_policies or {})

                    sf_url = db_cfg.salesforce_instance_url or ""
                    try:
                        from app.services.salesforce_service import salesforce_service
                        if salesforce_service.base_lightning_url:
                            sf_url = salesforce_service.base_lightning_url
                        elif salesforce_service.base_url:
                            sf_url = salesforce_service.base_url
                    except Exception as _exc:
                        logger.debug("Non-fatal exception ignored in %s:%s: %s", 'app/services/project_context_service.py', 107, _exc)

                    config = {
                        "project_id": project_id,
                        "jira_project_key": clean_key,
                        "project_name": folder_cfg.get("project_name", f"Project {clean_key}"),
                        "salesforce_org": {
                            "org_id": db_cfg.salesforce_org_id or getattr(salesforce_service, 'org_id', 'SFDC_LIVE_ORG'),
                            "instance_url": sf_url,
                            "api_version": db_cfg.salesforce_api_version or "59.0",
                            "sandbox_mode": db_cfg.sandbox_mode
                        },
                        "security_policies": merged_sec or {"password_min_length": 10, "require_approval_for_ddl": True},
                        "licenses": folder_cfg.get("licenses", {"total_user_licenses": 100, "allocated_user_licenses": 50}),
                        "vector_namespace": db_cfg.vector_namespace or f"project_{clean_key.lower()}_kb",
                        "sops": db_cfg.sops or []
                    }
                    return config
        except Exception as e:
            logger.debug(f"DB config overlay lookup note: {e}")

        # 2. Dynamic resolution fallback
        sf_url = ""
        try:
            from app.services.salesforce_service import salesforce_service
            if salesforce_service.base_lightning_url:
                sf_url = salesforce_service.base_lightning_url
            elif salesforce_service.base_url:
                sf_url = salesforce_service.base_url
        except Exception as _exc:
            logger.debug("Non-fatal exception ignored in %s:%s: %s", 'app/services/project_context_service.py', 137, _exc)

        config = dict(self._projects_cache.get(project_id, {}))
        if not config:
            config = {
                "project_id": project_id,
                "jira_project_key": clean_key,
                "project_name": f"Project {clean_key}",
                "salesforce_org": {
                    "org_id": getattr(salesforce_service, 'org_id', 'SFDC_LIVE_ORG'),
                    "instance_url": sf_url,
                    "api_version": "59.0",
                    "sandbox_mode": False
                },
                "security_policies": {"password_min_length": 8, "require_approval_for_ddl": True},
                "licenses": {"total_user_licenses": 50, "allocated_user_licenses": 35},
                "vector_namespace": f"project_{clean_key.lower()}_kb"
            }
        else:
            if sf_url:
                config.setdefault("salesforce_org", {})["instance_url"] = sf_url

        return config


    def get_project_sops(self, project_id_or_key: str) -> List[Dict[str, Any]]:
        """Loads project-specific Standard Operating Procedures (SOPs)."""
        project_id = self.resolve_project_id(project_id_or_key)
        sops_file = self.projects_dir / project_id / "sops" / "default_sops.json"
        if sops_file.exists():
            try:
                with open(sops_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    return data.get("sops", [])
            except Exception as e:
                logger.error(f"Error reading SOPs file {sops_file}: {e}")
        return []

    def get_security_policy(self, project_id_or_key: str) -> Dict[str, Any]:
        """Returns the project's security policy guardrail limits."""
        config = self.get_project_config(project_id_or_key)
        return config.get("security_policies", {})

    def list_available_projects(self) -> List[Dict[str, str]]:
        """Returns a list of all loaded project IDs and names."""
        return [
            {
                "project_id": pid,
                "jira_project_key": cfg.get("jira_project_key", ""),
                "project_name": cfg.get("project_name", pid)
            }
            for pid, cfg in self._projects_cache.items()
        ]

# Global Singleton Instance
project_context_service = PerTenant(ProjectContextService)
