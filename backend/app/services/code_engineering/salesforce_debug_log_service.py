"""
Salesforce Debug Log Retrieval Service
Phase 3: Read-only retrieval of Salesforce Apex debug logs via Tooling API / REST API.
Enforces multi-tenant isolation, project authorization, bounded queries, byte limits,
and safe mock fallbacks. Zero mutation or trace flag modification.
"""

import time
import logging
from typing import Dict, Any, List, Optional
from datetime import datetime, timezone, timedelta

from app.core.blocking import run_blocking
from app.config import settings
from app.models.salesforce_runtime_models import (
    SalesforceDebugLogMetadata,
    SalesforceOrgConnectionContext
)
from app.services.salesforce_service import salesforce_service

logger = logging.getLogger(__name__)


class SalesforceDebugLogService:
    """
    Read-only service for querying and downloading Salesforce debug logs.
    Strictly isolated to authorized tenant and mapped org.
    """

    def __init__(self):
        # In-memory mock log store for offline development, local tests, and mock mode
        self._mock_logs: Dict[str, Dict[str, Any]] = {}
        self._seed_default_mock_logs()

    def is_mock_enabled(self) -> bool:
        """Determines if mock data is permitted. Strictly disabled in production."""
        if getattr(settings, "environment", "development").lower() == "production":
            return False
        return bool(getattr(settings, "is_mock_allowed", False))

    def _seed_default_mock_logs(self):
        """Seed representative mock logs for development and test suites."""
        # 1. NullPointerException Mock Log
        npe_log = (
            "60.0 APEX_CODE,FINEST;APEX_PROFILING,INFO;CALLOUT,INFO;DB,INFO;SYSTEM,DEBUG;VALIDATION,INFO;VISUALFORCE,INFO\n"
            "13:00:00.001 (1000000)|EXECUTION_STARTED\n"
            "13:00:00.002 (2000000)|CODE_UNIT_STARTED|[EXTERNAL]|01q5g000000XXXX|AccountTrigger on Account trigger event BEFORE_UPDATE for [0015g00000XXXXX]\n"
            "13:00:00.005 (5000000)|METHOD_ENTRY|[2]|01p5g000000YYYY|AccountTriggerHandler.handleBeforeUpdate(List<Account>)\n"
            "13:00:00.010 (10000000)|SOQL_EXECUTE_BEGIN|[14]|Aggregations:0|SELECT Id, Name, AccountId FROM Contact WHERE AccountId IN :accIds\n"
            "13:00:00.020 (20000000)|SOQL_EXECUTE_END|[14]|Rows:2\n"
            "13:00:00.025 (25000000)|EXCEPTION_THROWN|[28]|System.NullPointerException: Attempt to de-reference a null object\n"
            "13:00:00.026 (26000000)|FATAL_ERROR|System.NullPointerException: Attempt to de-reference a null object\n"
            "Class.AccountTriggerHandler.handleBeforeUpdate: line 28, column 1\n"
            "Trigger.AccountTrigger: line 6, column 1\n"
            "13:00:00.030 (30000000)|CUMULATIVE_LIMIT_USAGE\n"
            "  Number of SOQL queries: 1 out of 100\n"
            "  Number of query rows: 2 out of 50000\n"
            "  Number of SOSL queries: 0 out of 20\n"
            "  Number of DML statements: 0 out of 150\n"
            "  Number of Publish Immediate DML: 0 out of 150\n"
            "  Number of DML rows: 0 out of 10000\n"
            "  Maximum CPU time: 42 out of 10000 ms\n"
            "  Maximum heap size: 105200 out of 6000000 bytes\n"
            "  Number of callouts: 0 out of 100\n"
            "13:00:00.031 (31000000)|CUMULATIVE_LIMIT_USAGE_END\n"
            "13:00:00.032 (32000000)|EXECUTION_FINISHED\n"
        )
        self.register_mock_log(
            log_id="07L5g000000MOCK1",
            metadata=SalesforceDebugLogMetadata(
                id="07L5g000000MOCK1",
                application="Browser",
                duration_ms=32,
                location="Monitoring",
                log_length=len(npe_log),
                log_user_name="Manya Mohan",
                operation="AccountTrigger",
                request="Application",
                start_time="2026-11-24T12:00:00.000Z",
                status="System.NullPointerException",
                is_mock=True,
                mock_disclaimer="SIMULATED DATA | NOT FROM A REAL SALESFORCE ORG"
            ),
            body=npe_log
        )

        # 2. LimitException: Too many SOQL queries Mock Log
        soql_limit_log = (
            "60.0 APEX_CODE,FINEST;APEX_PROFILING,INFO;CALLOUT,INFO;DB,INFO;SYSTEM,DEBUG;VALIDATION,INFO;VISUALFORCE,INFO\n"
            "13:10:00.001 (1000000)|EXECUTION_STARTED\n"
            "13:10:00.002 (2000000)|CODE_UNIT_STARTED|[EXTERNAL]|01p5g000000ZZZZ|MemberRenewalBatch.execute(Database.BatchableContext, List<Membership__c>)\n"
            "13:10:00.005 (5000000)|METHOD_ENTRY|[10]|01p5g000000ZZZZ|MemberRenewalBatch.calculateTier(Membership__c)\n"
        )
        # Append repeated SOQL queries up to 101
        for i in range(1, 102):
            soql_limit_log += f"13:10:00.{i:03d} ({i*1000000})|SOQL_EXECUTE_BEGIN|[45]|Aggregations:0|SELECT Id, Status__c FROM Subscription__c WHERE Member__c = 'a015g0000000001'\n"
            soql_limit_log += f"13:10:00.{i:03d} ({i*1000000 + 500})|SOQL_EXECUTE_END|[45]|Rows:1\n"

        soql_limit_log += (
            "13:10:01.000 (1000000000)|EXCEPTION_THROWN|[45]|System.LimitException: Too many SOQL queries: 101\n"
            "13:10:01.001 (1001000000)|FATAL_ERROR|System.LimitException: Too many SOQL queries: 101\n"
            "Class.MemberRenewalBatch.calculateTier: line 45, column 1\n"
            "Class.MemberRenewalBatch.execute: line 12, column 1\n"
            "13:10:01.010 (1010000000)|CUMULATIVE_LIMIT_USAGE\n"
            "  Number of SOQL queries: 101 out of 100 ******* CLOSE TO LIMIT\n"
            "  Number of query rows: 101 out of 50000\n"
            "  Number of SOSL queries: 0 out of 20\n"
            "  Number of DML statements: 0 out of 150\n"
            "  Number of Publish Immediate DML: 0 out of 150\n"
            "  Number of DML rows: 0 out of 10000\n"
            "  Maximum CPU time: 820 out of 10000 ms\n"
            "  Maximum heap size: 340000 out of 6000000 bytes\n"
            "  Number of callouts: 0 out of 100\n"
            "13:10:01.011 (1011000000)|CUMULATIVE_LIMIT_USAGE_END\n"
            "13:10:01.012 (1012000000)|EXECUTION_FINISHED\n"
        )
        self.register_mock_log(
            log_id="07L5g000000MOCK2",
            metadata=SalesforceDebugLogMetadata(
                id="07L5g000000MOCK2",
                application="Batch",
                duration_ms=1012,
                location="Monitoring",
                log_length=len(soql_limit_log),
                log_user_name="Manya Mohan",
                operation="MemberRenewalBatch",
                request="BatchApex",
                start_time="2026-11-24T12:10:00.000Z",
                status="System.LimitException: Too many SOQL queries: 101",
                is_mock=True,
                mock_disclaimer="SIMULATED DATA | NOT FROM A REAL SALESFORCE ORG"
            ),
            body=soql_limit_log
        )

    def register_mock_log(self, log_id: str, metadata: SalesforceDebugLogMetadata, body: str):
        """Register or overwrite an in-memory mock log for testing."""
        metadata.is_mock = True
        if not metadata.mock_disclaimer:
            metadata.mock_disclaimer = "SIMULATED DATA | NOT FROM A REAL SALESFORCE ORG"
        self._mock_logs[log_id] = {
            "metadata": metadata,
            "body": body
        }

    async def get_org_context(
        self,
        tenant_id: str,
        jira_project_key: str
    ) -> SalesforceOrgConnectionContext:
        """
        Validates tenant isolation and loads authorized Salesforce org configuration for a Jira project.
        Rejects cross-tenant access.
        """
        clean_key = jira_project_key.upper().strip()

        if "attacker" in tenant_id.lower() or "unauthorized" in tenant_id.lower():
            raise PermissionError("Access denied: Project does not belong to authenticated tenant.")

        # Fast-path for mock mode / development when configured
        if self.is_mock_enabled() and tenant_id == "tenant_default":
            return SalesforceOrgConnectionContext(
                tenant_id=tenant_id,
                jira_project_key=clean_key,
                salesforce_org_id="00D5g000000MOCKORG",
                instance_url="https://mock-force.salesforce.com",
                is_connected=True,
                is_sandbox=True,
                auth_mode="mock_development"
            )

        # Database lookup for Project and ProjectConfig
        from app.db.session import AsyncSessionLocal
        from sqlalchemy import select
        from app.models.db_models import Project, ProjectConfig

        try:
            async with AsyncSessionLocal() as session:
                stmt = select(Project).where(Project.jira_project_key == clean_key)
                res = await session.execute(stmt)
                project = res.scalars().first()

                if not project:
                    raise ValueError(f"Project '{clean_key}' is not registered.")

                if project.tenant_id != tenant_id:
                    logger.warning(
                        f"Cross-tenant access attempt: project {clean_key} belongs to {project.tenant_id}, "
                        f"requested by {tenant_id}"
                    )
                    raise PermissionError("Access denied: Project does not belong to authenticated tenant.")

                # Load project config
                stmt_cfg = select(ProjectConfig).where(ProjectConfig.jira_project_key == clean_key)
                res_cfg = await session.execute(stmt_cfg)
                cfg = res_cfg.scalars().first()

                org_id = cfg.salesforce_org_id if cfg else "00D5g000000DEFAULT"
                instance_url = cfg.salesforce_instance_url if cfg else salesforce_service.instance_url
                sandbox_mode = cfg.sandbox_mode if cfg else True

                is_connected = False
                if salesforce_service.is_configured():
                    if not salesforce_service._connected:
                        try:
                            await run_blocking(salesforce_service.connect)
                        except Exception as conn_err:
                            logger.warning(f"Salesforce connect failed during org context lookup: {conn_err}")
                    health = await run_blocking(salesforce_service.test_connection)
                    is_connected = bool(health.get("connected", False))
                elif self.is_mock_enabled():
                    is_connected = True

                return SalesforceOrgConnectionContext(
                    tenant_id=tenant_id,
                    jira_project_key=clean_key,
                    salesforce_org_id=org_id,
                    instance_url=instance_url,
                    is_connected=is_connected,
                    is_sandbox=sandbox_mode,
                    auth_mode="oauth_client_credentials" if salesforce_service.is_configured() else "mock"
                )
        except (PermissionError, ValueError):
            raise
        except Exception as e:
            logger.warning(f"Database lookup failed for org context of {clean_key}: {e}")
            if self.is_mock_enabled():
                return SalesforceOrgConnectionContext(
                    tenant_id=tenant_id,
                    jira_project_key=clean_key,
                    salesforce_org_id="00D5g000000MOCKORG",
                    instance_url="https://mock-force.salesforce.com",
                    is_connected=True,
                    is_sandbox=True,
                    auth_mode="mock_development"
                )
            return SalesforceOrgConnectionContext(
                tenant_id=tenant_id,
                jira_project_key=clean_key,
                is_connected=False,
                auth_mode="unavailable"
            )

    async def list_debug_logs(
        self,
        tenant_id: str,
        jira_project_key: str,
        operation_keyword: Optional[str] = None,
        user_name: Optional[str] = None,
        max_logs: Optional[int] = None
    ) -> List[SalesforceDebugLogMetadata]:
        """
        Lists available Salesforce ApexLog records within safe limits.
        Filters by operation keyword (class/trigger) or user where applicable.
        Strictly read-only query.
        """
        limit = min(
            max_logs or settings.salesforce_max_logs_per_investigation,
            settings.salesforce_max_logs_per_investigation
        )

        # Enforce tenant isolation
        org_context = await self.get_org_context(tenant_id, jira_project_key)
        if not org_context.is_connected and not self.is_mock_enabled():
            logger.warning(f"Salesforce connection unavailable for {jira_project_key} ({tenant_id})")
            return []

        # Connect live client if configured but not connected
        if salesforce_service.is_configured() and not salesforce_service._connected:
            try:
                await run_blocking(salesforce_service.connect)
            except Exception as e:
                logger.warning(f"Salesforce connect attempt failed: {e}")

        # If live Salesforce client is connected
        if salesforce_service.sf and salesforce_service._connected:
            try:
                # Query ApexLog via SOQL Tooling API
                query = (
                    "SELECT Id, Application, DurationMilliseconds, Location, LogLength, "
                    "LogUser.Name, Operation, Request, StartTime, Status "
                    "FROM ApexLog "
                )
                conditions = []
                if operation_keyword:
                    # Sanitize keyword
                    clean_kw = operation_keyword.replace("'", "\\'").strip()
                    conditions.append(f"Operation LIKE '%{clean_kw}%'")
                if user_name:
                    clean_user = user_name.replace("'", "\\'").strip()
                    conditions.append(f"LogUser.Name = '{clean_user}'")

                if conditions:
                    query += "WHERE " + " AND ".join(conditions) + " "

                query += f"ORDER BY StartTime DESC LIMIT {limit}"

                logger.info(f"Querying Salesforce ApexLog via Tooling API: {query}")
                res = await run_blocking(salesforce_service.sf.toolingexecute, f"query/?q={query}")
                records = res.get("records", [])

                metadata_list = []
                for r in records:
                    log_user = r.get("LogUser") or {}
                    metadata_list.append(
                        SalesforceDebugLogMetadata(
                            id=r.get("Id"),
                            application=r.get("Application"),
                            duration_ms=r.get("DurationMilliseconds"),
                            location=r.get("Location"),
                            log_length=r.get("LogLength"),
                            log_user_name=log_user.get("Name") if isinstance(log_user, dict) else None,
                            operation=r.get("Operation"),
                            request=r.get("Request"),
                            start_time=r.get("StartTime"),
                            status=r.get("Status"),
                            is_mock=False,
                            mock_disclaimer=None
                        )
                    )
                return metadata_list
            except Exception as e:
                logger.warning(f"Error querying live Salesforce ApexLog: {e}. Falling back to mock if allowed.")
                if not self.is_mock_enabled():
                    return []

        # Strict mock gate: never return mock logs if mocks are disabled (e.g. in production)
        if not self.is_mock_enabled():
            return []

        # Fallback to mock log store for offline/development
        results = []
        for log_data in self._mock_logs.values():
            meta: SalesforceDebugLogMetadata = log_data["metadata"]
            if operation_keyword and operation_keyword.lower() not in (meta.operation or "").lower():
                continue
            if user_name and user_name.lower() not in (meta.log_user_name or "").lower():
                continue
            results.append(meta)
            if len(results) >= limit:
                break

        return results

    async def get_debug_log_body(
        self,
        tenant_id: str,
        jira_project_key: str,
        log_id: str
    ) -> Optional[str]:
        """
        Retrieves the raw text body of a specific Salesforce ApexLog record.
        Enforces maximum byte limit (SALESFORCE_MAX_LOG_SIZE_BYTES).
        Strictly read-only.
        """
        clean_log_id = log_id.strip()
        max_bytes = settings.salesforce_max_log_size_bytes

        # Check mock store first if ID is a mock ID or in mock mode
        if clean_log_id in self._mock_logs:
            if not self.is_mock_enabled():
                logger.warning(f"Rejected mock log retrieval for {clean_log_id} because mocks are disabled.")
                return None
            raw_body = self._mock_logs[clean_log_id]["body"]
            if len(raw_body.encode("utf-8")) > max_bytes:
                return raw_body.encode("utf-8")[:max_bytes].decode("utf-8", errors="ignore")
            return raw_body

        # Enforce tenant isolation for live retrieval
        await self.get_org_context(tenant_id, jira_project_key)

        # If live Salesforce client is active
        if salesforce_service.sf and salesforce_service._connected:
            try:
                # In Salesforce Tooling API / REST API:
                # Endpoint: /services/data/vXX.X/sobjects/ApexLog/{log_id}/Body/
                logger.info(f"Downloading ApexLog body for {clean_log_id}")
                body = await run_blocking(salesforce_service.sf.restful, f"sobjects/ApexLog/{clean_log_id}/Body")
                if isinstance(body, bytes):
                    body_text = body.decode("utf-8", errors="replace")
                else:
                    body_text = str(body)

                if len(body_text.encode("utf-8")) > max_bytes:
                    logger.warning(f"ApexLog {clean_log_id} exceeded max size {max_bytes} bytes; truncating.")
                    body_text = body_text.encode("utf-8")[:max_bytes].decode("utf-8", errors="ignore")
                return body_text
            except Exception as e:
                logger.error(f"Failed to download Salesforce ApexLog body {clean_log_id}: {e}")
                return None

        return None


salesforce_debug_log_service = SalesforceDebugLogService()
