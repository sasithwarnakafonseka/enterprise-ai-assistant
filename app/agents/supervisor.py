"""Supervisor agent: intent understanding, task decomposition, routing."""
from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Literal

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from app.agents.base import node
from app.agents.prompts import ROUTER, system_prompt
from app.agents.state import AgentState
from app.core.config import get_settings
from app.core.events import emit
from app.llm.provider import get_llm

Intent = Literal["smalltalk", "knowledge_qa", "deep_research", "enterprise_lookup", "analytics", "admin_action",
                 "out_of_scope"]
WORKERS = ("retrieval", "research", "tools")


class RouteDecision(BaseModel):
    intent: Intent
    agents: list[Literal["retrieval", "research", "tools"]] = Field(default_factory=list)
    document_type: Literal["incident", "policy", "architecture", "runbook", "product_spec", "meeting_notes"] | None = None
    department: str | None = None
    created_after: str | None = Field(None, description="YYYY-MM-DD")
    subtasks: list[str] = Field(default_factory=list)
    rationale: str = ""


DOC_TYPE_WORDS = {
    "incident": ("incident report", "outage", "postmortem", "post-mortem", "failure report"),
    "policy": ("policy", "policies", "allowed to", "rule"),
    "runbook": ("runbook", "how do i fix", "mitigate", "troubleshoot", "steps to"),
    "architecture": ("architecture", "design of", "components"),
    "product_spec": ("product spec", "specification"),
    "meeting_notes": ("meeting", "minutes", "decided", "decision"),
}


CATALOG_PHRASES = ("what document", "which document", "list document", "list the document", "documents i have",
                   "documents do i have", "documents can i", "what can i access", "what do i have access",
                   "my documents", "available documents", "what documents")
STATUS_PHRASES = ("system live", "systems live", "systems are live", "system status", "systems up", "systems down",
                  "service status", "services up", "services down", "status of", "is anything down", "any outage now",
                  "operational", "health of")


def is_catalog_question(q: str) -> bool:
    return any(k in q.lower() for k in CATALOG_PHRASES)


def is_status_question(q: str) -> bool:
    return any(k in q.lower() for k in STATUS_PHRASES)


STAT_SUBJECTS = ("incident", "outage", "transaction", "sev1", "sev2", "sev3", "severity", "failure", "ticket",
                 "root cause", "mttr", "downtime")


def heuristic_route(question: str) -> RouteDecision:
    q = question.lower()
    words = set(re.findall(r"[a-z]+", q))
    doc_type = next((t for t, kws in DOC_TYPE_WORDS.items() if any(k in q for k in kws)), None)
    created_after = None
    if "last year" in q or "past year" in q or "last 12 months" in q:
        created_after = (date.today() - timedelta(days=365)).isoformat()
    elif "this year" in q:
        created_after = f"{date.today().year}-01-01"

    if words & {"hi", "hello", "hey", "thanks", "thank"} and len(words) <= 5:
        return RouteDecision(intent="smalltalk", rationale="greeting")
    if any(k in q for k in ("reindex", "re-index", "rebuild the index", "audit log", "audit trail", "sync the nas",
                            "nas sync", "sync nas", "network share", "file server")):
        return RouteDecision(intent="admin_action", agents=["tools"], rationale="administrative operation")
    if is_catalog_question(question):
        return RouteDecision(intent="enterprise_lookup", agents=["tools"],
                             rationale="list the documents this user may access")
    from app.tools.bank_data import detect_topic

    if detect_topic(question) and get_settings().bank_data_enabled:
        return RouteDecision(intent="enterprise_lookup", agents=["tools"],
                             rationale="our bank's public product data (AnybanQ MCP, our bank only)")
    research = any(k in q for k in ("summari", "recurring", "patterns", "trend", "across all", "all outage",
                                    "all incident", "root causes", "compare", "over the year", "last year"))
    # statistics only when counting RECORDS (incidents, outages, transactions); "how many custodians does X
    # require" is a fact question for document search, not an analysis job
    numeric = any(k in q for k in ("how many", "count", "statistic", "average", "breakdown", "analy", "total")) and \
        any(k in q for k in STAT_SUBJECTS)
    live = is_status_question(q) or any(k in q for k in ("who ", "owner", "on-call", "on call", "contact", "service status", "status of",
                                "open incident", "live", "currently", "employee directory", "directory", "slo"))
    if research:
        agents = ["research"] + (["tools"] if numeric else [])
        return RouteDecision(intent="deep_research", agents=agents, document_type=doc_type or "incident",
                             created_after=created_after,
                             subtasks=["explore catalog", "select documents", "analyse in batches", "aggregate"],
                             rationale="multi-document aggregation -> recursive research")
    if live:
        agents = (["retrieval", "tools"] if doc_type else ["tools"])
        return RouteDecision(intent="enterprise_lookup", agents=agents, document_type=doc_type,
                             rationale="needs live enterprise data via MCP")
    if numeric:
        return RouteDecision(intent="analytics", agents=["retrieval", "tools"], document_type=doc_type,
                             created_after=created_after, rationale="statistics over retrieved records")
    return RouteDecision(intent="knowledge_qa", agents=["retrieval"], document_type=doc_type,
                         created_after=created_after, rationale="answerable from document search")


@node("supervisor", "understanding intent and planning which agents to run")
async def supervisor(state: AgentState) -> dict:
    question = state.get("standalone_question") or state["question"]
    prompt = ROUTER.format(today=date.today().isoformat(), summary=state.get("summary") or "(none)", question=question)
    decision, model = await get_llm().structured(
        "supervisor_route", [SystemMessage(system_prompt()), HumanMessage(prompt)], RouteDecision,
        heuristic=lambda: heuristic_route(question))
    plan = [a for a in dict.fromkeys(decision.agents) if a in WORKERS]
    filters = {k: v for k, v in {"document_type": decision.document_type, "department": decision.department,
                                 "created_after": decision.created_after}.items() if v}
    emit("plan", f"Intent: {decision.intent} → plan: {' → '.join(plan) or 'respond directly'}",
         intent=decision.intent, plan=plan, filters=filters, subtasks=decision.subtasks,
         rationale=decision.rationale, model=model)
    return {"intent": decision.intent, "plan": plan, "filters": filters, "subtasks": decision.subtasks,
            "routing_rationale": decision.rationale}


def dispatch(state: AgentState) -> str:
    """Conditional edge: next unfinished worker from the plan, else respond."""
    if state.get("blocked"):
        return "refuse"
    if state.get("pending_approval"):
        return "human_approval"
    done = set(state.get("completed", []))
    for agent in state.get("plan", []):
        if agent not in done:
            return f"{agent}_agent"
    return "response_agent"
