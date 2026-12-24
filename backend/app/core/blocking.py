"""Running blocking calls, such as simple-salesforce, without stalling the event loop."""
import asyncio
from typing import Any, Callable, TypeVar

T = TypeVar("T")


async def run_blocking(fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    """
    Runs fn in a worker thread, in the caller's tenant.

    A thread cannot be interrupted, so if the caller is cancelled (the per-ticket timeout does
    this) we wait for fn to finish before letting go. Otherwise a Salesforce write could still be
    in flight while the ticket lock is released and a retry starts the same write again.
    """
    task = asyncio.ensure_future(asyncio.to_thread(fn, *args, **kwargs))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        if not task.done():
            await asyncio.wait({task})
        if not task.cancelled():
            task.exception()  # mark it retrieved; the cancellation is what gets reported
        raise
