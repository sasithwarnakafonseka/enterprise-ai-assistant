"""Shared graph state.

Only `messages` uses a reducer (append). Every other field is owned by one
agent and overwritten, and per-turn fields are reset by the input guard at
the start of each turn so nothing from a previous turn leaks into this one
(except deliberate memory: messages + rolling summary).
"""
from __future__ import annotations

from typing import Annotated, Any, TypedDict

from langchain_core.messages import BaseMessage
from langgraph.graph.message import add_messages


class AgentState(TypedDict, total=False):
    # persistent across turns (checkpointer)
    messages: Annotated[list[BaseMessage], add_messages]
    summary: str
    turn_count: int

    # identity - set by the API from the verified JWT, never by the model
    user: dict
    session_id: str

    # per turn
    question: str
    standalone_question: str
    input_risk: dict
    blocked: bool
    intent: str
    plan: list[str]
    completed: list[str]
    filters: dict
    subtasks: list[str]
    routing_rationale: str
    evidence: list[dict]
    research: dict | None
    tool_results: list[dict]
    pending_approval: dict | None
    memory: dict
    answer: str
    model_used: str
    validation: dict
    attempts: int
    retry_feedback: str
    errors: list[dict]
    degraded: list[str]


PER_TURN_DEFAULTS: dict[str, Any] = {
    "standalone_question": "", "input_risk": {}, "blocked": False, "intent": "", "plan": [], "completed": [],
    "filters": {}, "subtasks": [], "routing_rationale": "", "evidence": [], "research": None, "tool_results": [],
    "pending_approval": None, "memory": {}, "answer": "", "model_used": "", "validation": {}, "attempts": 0,
    "retry_feedback": "", "errors": [], "degraded": [],
}
