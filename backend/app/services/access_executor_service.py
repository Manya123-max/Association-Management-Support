import logging
from typing import Dict, Any, List
from app.services.policy import policy_engine, set_execution_context, PolicyViolationError, PolicyApprovalRequiredError
from app.services.ops_mcp_service import ops_mcp_registry

logger = logging.getLogger("access_executor_service")
logger.setLevel(logging.INFO)

OP_TO_TOOL_MAP = {
    "provision_user": "ops_provision_user",
    "deactivate_user": "ops_deactivate_user",
    "reactivate_user": "ops_reactivate_user",
    "assign_permission_set": "ops_assign_permission_set",
    "remove_permission_set": "ops_remove_permission_set",
    "assign_permission_set_license": "ops_assign_permission_set_license",
    "remove_permission_set_license": "ops_remove_permission_set_license"
}

class AccessExecutorService:
    """
    Gateway Executor Engine:
    Executes plan operations sequentially through the policy-guarded MCP Tool Registry.
    Enforces idempotency, PolicyEngine.guard checks, and license dependency ordering.
    """

    async def execute_plan(self, plan: Dict[str, Any], actor: str = "agent") -> Dict[str, Any]:
        ticket_key = plan.get("ticket_key", "UNKNOWN")
        env = plan.get("env")
        approver = plan.get("approver_email")

        # Set execution context for Policy Engine
        set_execution_context(actor=actor, env=env, approver=approver)
        env = (env or "production").lower()

        if plan.get("requires_approval") and not approver and env in ["prod", "production"]:
            logger.warning(f"Execution Blocked: Plan for {ticket_key} requires explicit approval.")
            return {
                "success": False,
                "status": "requires_approval",
                "error": "Plan requires explicit human approval before execution."
            }

        results = []
        already_done_count = 0

        for idx, op_def in enumerate(plan.get("operations", [])):
            op_type = op_def.get("op")
            
            # If plan builder already identified operation as already done
            if op_def.get("status") == "already_done":
                already_done_count += 1
                results.append({"operation": op_type, "status": "already_done", "success": True})
                continue

            tool_name = OP_TO_TOOL_MAP.get(op_type)
            if not tool_name:
                return {
                    "success": False,
                    "error": f"Unknown operation type '{op_type}' in execution plan."
                }

            # Construct tool arguments
            args = dict(op_def)
            args.pop("op", None)

            # Evaluate Policy Guardrail before DML
            try:
                policy_engine.guard(tool_name, args)
            except (PolicyViolationError, PolicyApprovalRequiredError) as pe:
                logger.error(f"Policy Engine blocked execution of {tool_name}: {pe}")
                return {
                    "success": False,
                    "status": "policy_blocked",
                    "error": str(pe)
                }

            # Execute DML via MCP Gateway
            res = await ops_mcp_registry.execute_tool(tool_name, args)
            
            if res.get("status") == "already_done":
                already_done_count += 1

            if not res.get("success", False):
                logger.error(f"Operation {tool_name} failed: {res.get('error')}")
                return {
                    "success": False,
                    "failed_op": tool_name,
                    "error": res.get("error", "Execution failed")
                }

            results.append({"operation": op_type, "result": res, "success": True})

        return {
            "success": True,
            "ticket_key": ticket_key,
            "total_ops": len(plan.get("operations", [])),
            "executed_ops": len(results),
            "already_done_ops": already_done_count,
            "results": results
        }

access_executor_service = AccessExecutorService()
