# pragma: no error-handling - only awaits the thread; its errors reach the caller unchanged
"""[FR-01] Run blocking database work without blocking the event loop.

Citations: SAD.md:42
"""

import asyncio
from collections.abc import Callable
from typing import ParamSpec, TypeVar

P = ParamSpec("P")
T = TypeVar("T")


async def run_blocking(function: Callable[P, T], *args: P.args, **kwargs: P.kwargs) -> T:
    """[FR-01] Run the function in a thread and return its result.

    A cancelled caller still waits for the thread, so the session is never closed
    under a running transaction; the cancellation then propagates.

    Citations: SAD.md:42
    """
    work = asyncio.create_task(asyncio.to_thread(function, *args, **kwargs))
    try:
        return await asyncio.shield(work)
    finally:
        await asyncio.wait({work})
