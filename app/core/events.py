"""Agent activity events -> LangGraph custom stream -> SSE -> Streamlit panel.

Nodes and tools call `emit(...)`. Inside a LangGraph run the event is pushed
through `get_stream_writer()` (stream_mode="custom"), so the UI can show what
the agent is doing *while* it is doing it. Outside a graph run it is a no-op.
"""
from __future__ import annotations

import time
from typing import Any

from langgraph.config import get_stream_writer

from app.core.logging import get_logger

log = get_logger("agent.activity")

EVENT_TYPES = {"node", "tool", "retrieval", "memory", "validation", "security", "plan", "error", "approval"}


def emit_token(text: str, reset: bool = False) -> None:
    """Streaming answer tokens (not logged individually). reset=True clears a rejected draft."""
    try:
        get_stream_writer()({"type": "token", "text": text, "reset": reset})
    except Exception:
        pass


def emit(event_type: str, message: str, **data: Any) -> None:
    payload = {"type": event_type, "message": message, "ts": round(time.time(), 3), **data}
    log.info("activity", **payload)
    try:
        get_stream_writer()(payload)
    except Exception:  # not inside a graph run (unit tests, scripts)
        pass
