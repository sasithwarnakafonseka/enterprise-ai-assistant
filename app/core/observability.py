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
        os.environ["LANGSMITH_ENDPOINT"] = s.langsmith_endpoint
    log.info("tracing.configured", enabled=enabled, project=s.langsmith_project)
    return enabled


@lru_cache
def get_client():
    from langsmith import Client

    s = get_settings()
    return Client(api_key=s.langsmith_api_key or None, api_url=s.langsmith_endpoint,
                  hide_inputs=redact_obj, hide_outputs=redact_obj)


def check_langsmith() -> tuple[bool, str]:
    """Verify the key against the configured endpoint. Never returns or logs the key."""
    s = get_settings()
    if not (s.langsmith_tracing and s.langsmith_api_key):
        return False, "LANGSMITH_TRACING=true and LANGSMITH_API_KEY are not both set"
    from langsmith import Client

    try:
        next(iter(Client(api_key=s.langsmith_api_key, api_url=s.langsmith_endpoint).list_projects(limit=1)), None)
        return True, f"key accepted by {s.langsmith_endpoint}"
    except Exception as exc:
        msg = str(exc)
        if "401" in msg or "Invalid token" in msg or "Unauthorized" in msg:
            other = ("https://eu.api.smith.langchain.com" if "eu." not in s.langsmith_endpoint
                     else "https://api.smith.langchain.com")
            return False, (f"LangSmith rejected the key at {s.langsmith_endpoint}. If your LangSmith address in the "
                           f"browser starts with eu., add LANGSMITH_ENDPOINT={other} to .env; otherwise create a new "
                           "key (Settings -> API Keys) and paste it into .env exactly, with no spaces or quotes")
        return False, f"could not reach LangSmith: {type(exc).__name__}"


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
