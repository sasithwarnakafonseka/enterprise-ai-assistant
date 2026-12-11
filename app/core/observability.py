"""LangSmith integration.

Every chat turn is one root trace (run_name="chat_turn") whose children are the
LangGraph nodes (agent transitions), LLM calls, the hybrid retriever
(run_type="retriever"), tool executions and MCP calls (run_type="tool").
Traces are tagged with role/intent and carry user/session metadata.

Privacy: a dedicated client redacts secrets, card numbers and national IDs
from inputs/outputs BEFORE they leave the network (hide_inputs/hide_outputs).
"""
from __future__ import annotations

import os
from functools import lru_cache

from app.core.config import get_settings
from app.core.logging import get_logger
from app.security.redaction import redact_obj

log = get_logger(__name__)


def configure_tracing() -> bool:
    s = get_settings()
    enabled = bool(s.langsmith_tracing and s.langsmith_api_key)
    os.environ["LANGSMITH_TRACING"] = "true" if enabled else "false"
    if enabled:
        os.environ["LANGSMITH_API_KEY"] = s.langsmith_api_key
        os.environ["LANGSMITH_PROJECT"] = s.langsmith_project
    log.info("tracing.configured", enabled=enabled, project=s.langsmith_project)
    return enabled


@lru_cache
def get_client():
    from langsmith import Client

    return Client(hide_inputs=redact_obj, hide_outputs=redact_obj)


def tracer_callbacks() -> list:
    if os.environ.get("LANGSMITH_TRACING") != "true":
        return []
    from langchain_core.tracers.langchain import LangChainTracer

    return [LangChainTracer(project_name=get_settings().langsmith_project, client=get_client())]


def send_feedback(run_id: str, score: int, comment: str = "") -> bool:
    if os.environ.get("LANGSMITH_TRACING") != "true":
        return False
    try:
        get_client().create_feedback(run_id, key="user_rating", score=score, comment=comment or None)
        return True
    except Exception as exc:
        log.warning("feedback.langsmith_failed", error=str(exc))
        return False
