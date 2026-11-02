import asyncio
import logging
from typing import TypeVar, Coroutine, Any, Optional

logger = logging.getLogger("agent_limits")
logger.setLevel(logging.INFO)

DEFAULT_MAX_TURNS = 10
DEFAULT_TIMEOUT_SECONDS = 90.0
DEFAULT_MAX_TOKENS_BUDGET = 8000

T = TypeVar("T")


class TicketExecutionTimeoutError(Exception):
    """Raised when an agent execution exceeds the per-ticket safety time limit."""
    pass


async def run_with_limits(
    coro: Coroutine[Any, Any, T],
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    ticket_id: Optional[str] = None
) -> T:
    """
    Executes a ticket reasoning or resolution coroutine within a strict safety timeout.
    Prevents runaway loops, stuck network sockets, and unhandled recursive retries.
    """
    try:
        return await asyncio.wait_for(coro, timeout=timeout_seconds)
    except asyncio.TimeoutError:
        logger.error(f"[AgentLimits] Ticket {ticket_id or 'unknown'} exceeded timeout of {timeout_seconds}s.")
        raise TicketExecutionTimeoutError(f"Execution exceeded maximum safety timeout limit of {timeout_seconds} seconds.")
