"""
Agent Services Package.
Provides lazy-loaded access to specialized agents to prevent circular dependency deadlocks.
"""
import importlib
from typing import Any

__all__ = [
    "nexus_ai_engine",
    "sfdc_sync_agent",
    "log_sanitizer_agent",
    "infra_cert_agent",
    "agent_orchestrator",
    "data_loader_agent",
    "identity_access_agent",
    "schema_admin_agent",
    "data_ops_agent",
    "app_feature_agent",
    "reporting_agent",
    "coordinator_agent",
    "ticket_classifier",
    "TicketClassificationResult",
    "ResolutionStep",
]

_EXPORTS = {
    "nexus_ai_engine": ("app.services.agents.nexus_ai_engine", "nexus_ai_engine"),
    "sfdc_sync_agent": ("app.services.agents.sfdc_sync_agent", "sfdc_sync_agent"),
    "log_sanitizer_agent": ("app.services.agents.log_sanitizer_agent", "log_sanitizer_agent"),
    "infra_cert_agent": ("app.services.agents.infra_cert_agent", "infra_cert_agent"),
    "agent_orchestrator": ("app.services.agents.agent_orchestrator", "agent_orchestrator"),
    "data_loader_agent": ("app.services.agents.data_loader_agent", "data_loader_agent"),
    "identity_access_agent": ("app.services.agents.identity_access_agent", "identity_access_agent"),
    "schema_admin_agent": ("app.services.agents.schema_admin_agent", "schema_admin_agent"),
    "data_ops_agent": ("app.services.agents.data_ops_agent", "data_ops_agent"),
    "app_feature_agent": ("app.services.agents.app_feature_agent", "app_feature_agent"),
    "reporting_agent": ("app.services.agents.reporting_agent", "reporting_agent"),
    "coordinator_agent": ("app.services.agents.coordinator_agent", "coordinator_agent"),
    "ticket_classifier": ("app.services.agents.ticket_classifier", "ticket_classifier"),
    "TicketClassificationResult": ("app.services.agents.ticket_classifier", "TicketClassificationResult"),
    "ResolutionStep": ("app.services.agents.ticket_classifier", "ResolutionStep"),
}

def __getattr__(name: str) -> Any:
    if name in _EXPORTS:
        module_path, attr_name = _EXPORTS[name]
        module = importlib.import_module(module_path)
        val = getattr(module, attr_name)
        globals()[name] = val
        return val
    raise AttributeError(f"module '{__name__}' has no attribute '{name}'")
