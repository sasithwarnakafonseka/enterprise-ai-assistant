"""Node wrapper: activity events, timing, and failure isolation.

If an agent raises, the error is recorded in state.errors and the graph keeps
going (the agent is marked completed). Downstream agents see exactly which
upstream step failed and the response agent tells the user what is partial.
This contains the "butterfly effect": one failing specialist cannot crash the
turn or silently corrupt the answer.
"""
from __future__ import annotations

import functools
import time

from langgraph.errors import GraphBubbleUp

from app.core.events import emit
from app.core.logging import get_logger

log = get_logger("agents")


def node(name: str, description: str, critical: bool = False):
    """critical=True: a security node fails CLOSED - its exception aborts the turn
    (the user gets a generic error) instead of letting the graph continue without
    the check. Non-critical agents fail soft and the graph degrades around them."""
    def deco(fn):
        @functools.wraps(fn)
        async def wrapper(state, *args, **kwargs):
            emit("node", f"▶ {name}: {description}", node=name, status="started")
            started = time.perf_counter()
            try:
                update = await fn(state, *args, **kwargs) or {}
                status = "completed"
            except GraphBubbleUp:
                raise  # human-in-the-loop interrupts must propagate
            except Exception as exc:
                log.exception("agent.failed", agent=name, critical=critical)
                if critical:
                    emit("error", f"{name} failed - security check unavailable, request stopped (fail-closed)",
                         node=name)
                    raise
                emit("error", f"{name} failed: {type(exc).__name__}", node=name, error=str(exc)[:300])
                update = {
                    "errors": [*state.get("errors", []), {"agent": name, "error": f"{type(exc).__name__}: {exc}"[:300]}],
                    "completed": [*state.get("completed", []), name.removesuffix("_agent")],
                }
                status = "failed"
            emit("node", f"■ {name} {status}", node=name, status=status,
                 duration_ms=int((time.perf_counter() - started) * 1000))
            return update
        return wrapper
    return deco
