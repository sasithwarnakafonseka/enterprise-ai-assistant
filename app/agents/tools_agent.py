"""Tools agent (enterprise data via MCP, Python analysis, admin tools) + human approval node.

The model proposes tool calls from the FULL catalogue (it is not told the
user's permissions) and the secure executor enforces RBAC. This makes the
authorisation boundary demonstrable: a viewer asking for the on-call engineer
gets a visible "denied" tool event - the agent cannot talk its way past it.
"""
from __future__ import annotations

import json
import re

from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.types import interrupt
from pydantic import BaseModel, Field

from app.agents.base import node
from app.agents.prompts import system_prompt
from app.agents.state import AgentState
from app.core.events import emit
from app.llm.provider import get_llm
from app.security.audit import get_audit
from app.tools import builtin  # noqa: F401
from app.tools.registry import REGISTRY, execute

ANALYSIS_CODE = """from_records = records
by_cause = Counter(r.get("root_cause_category") for r in from_records if r.get("root_cause_category"))
by_sev = Counter(r.get("severity") for r in from_records if r.get("severity"))
by_system = Counter(r.get("system") for r in from_records if r.get("system"))
failed = [r.get("failed_transactions", 0) for r in from_records]
result = {
  "incidents": len(from_records),
  "by_root_cause": dict(by_cause.most_common()),
  "by_severity": dict(by_sev),
  "by_system": dict(by_system.most_common()),
  "failed_transactions_total": sum(failed),
  "failed_transactions_avg": round(statistics.mean(failed), 1) if failed else 0,
}"""


class ToolCall(BaseModel):
    tool: str
    args: dict = Field(default_factory=dict)
    reason: str = ""


class ToolPlan(BaseModel):
    calls: list[ToolCall] = Field(default_factory=list, max_length=4)


def heuristic_tools(question: str, intent: str) -> ToolPlan:
    from app.agents.supervisor import is_catalog_question, is_status_question
    from app.tools.bank_data import detect_topic

    if is_catalog_question(question):
        return ToolPlan(calls=[ToolCall(tool="list_documents", args={}, reason="documents this user may access")])

    if found := detect_topic(question):
        topic, kw = found
        return ToolPlan(calls=[ToolCall(tool="our_bank_products", args={"topic": topic, **kw},
                                        reason="our bank's public data (AnybanQ MCP)")])
    q = question.lower()
    calls: list[ToolCall] = []
    if "reindex" in q or "re-index" in q or "rebuild the index" in q:
        calls.append(ToolCall(tool="reindex_documents", args={"reason": question[:180]}, reason="admin request"))
    if "nas" in q.split() or "network share" in q or "file server" in q:
        calls.append(ToolCall(tool="sync_nas", args={"reason": question[:180]}, reason="NAS document sync"))
    if "audit" in q:
        calls.append(ToolCall(tool="view_audit_log", args={"limit": 15}, reason="audit review"))
    services = ["card switch", "payment gateway", "interbank gateway", "merchant routing", "core banking batch",
                "mobile api"]
    svc = next((s for s in services if s in q), "")
    if any(k in q for k in ("who ", "owner", "on-call", "on call", "contact", "employee", "directory")):
        dept = next((d for d in ("payments", "operations", "security", "technology", "cards") if d in q), "")
        name = ""
        m = re.search(r"who is ([A-Z][a-z]+(?: [A-Z][a-z]+)?)", question)
        if m:
            name = m.group(1)
        calls.append(ToolCall(tool="employee_directory", args={"name": name, "department": dept or ("payments" if not name else "")},
                              reason="people lookup"))
    if svc or is_status_question(question) or any(k in q for k in ("slo", "dependencies")):
        calls.append(ToolCall(tool="service_catalog", args={"service": svc}, reason="service status"))
    if any(k in q for k in ("open incident", "live incident", "current incident", "incident tracker", "ticket")):
        status = "open" if "open" in q else ""
        calls.append(ToolCall(tool="incident_records", args={"system": svc, "status": status}, reason="live incidents"))
    from app.agents.supervisor import STAT_SUBJECTS

    if intent in ("analytics", "deep_research") or (
            any(k in q for k in ("how many", "count", "statistic", "breakdown", "average"))
            and any(k in q for k in STAT_SUBJECTS)):
        calls.append(ToolCall(tool="python_analysis", args={"code": ANALYSIS_CODE, "purpose": "aggregate incident metrics"},
                              reason="structured analysis"))
    return ToolPlan(calls=calls[:4])


def analysis_records(state: AgentState) -> list[dict]:
    """Structured records (metadata only) handed to the sandbox - no free text, so no injection surface."""
    by_doc: dict[str, dict] = {}
    for e in state.get("evidence", []):
        m = e["metadata"]
        rec = by_doc.setdefault(m["doc_id"], {k: m.get(k) for k in (
            "doc_id", "document_type", "department", "created_date", "severity", "system", "root_cause_category")})
        if m.get("section") == "Impact":
            mt = re.search(r"transactions: ([\d,]+)", e["text"])
            rec["failed_transactions"] = int(mt.group(1).replace(",", "")) if mt else 0
    return list(by_doc.values())


async def _run_calls(state: AgentState, calls: list[ToolCall], approved: bool = False) -> tuple[list, dict | None]:
    results, pending = [], None
    ctx = {"records": analysis_records(state)}
    for call in calls:
        outcome = await execute(call.tool, call.args, state["user"], approved=approved, context=ctx)
        if outcome.status == "needs_approval":
            pending = {"tool": call.tool, "args": call.args, "reason": call.reason}
            emit("approval", f"Human approval required for '{call.tool}'", tool=call.tool, args=call.args)
            continue
        results.append({**outcome.as_dict(), "args": call.args, "reason": call.reason})
    return results, pending


@node("tools_agent", "selecting and executing tools (MCP, analysis, admin)")
async def tools_agent(state: AgentState) -> dict:
    question = state.get("standalone_question") or state["question"]
    catalogue = [{"name": t.name, "description": t.description,
                  "args": t.args_model.model_json_schema().get("properties", {})} for t in REGISTRY.values()
                 if t.name != "knowledge_search"]
    prompt = (f"Choose the tool calls (max 4) needed to answer. Tools:\n{json.dumps(catalogue)}\n\n"
              f"For python_analysis, write code over `records` (list of dicts with doc_id, severity, system, "
              f"root_cause_category, created_date, failed_transactions) that sets `result`.\n"
              f"Intent: {state.get('intent')}\nQuestion: {question}")
    plan, model = await get_llm().structured(
        "tool_selection", [SystemMessage(system_prompt()), HumanMessage(prompt)], ToolPlan,
        heuristic=lambda: heuristic_tools(question, state.get("intent", "")))
    plan.calls = [c for c in plan.calls if c.tool in REGISTRY][:4]
    emit("plan", f"Tool plan: {[c.tool for c in plan.calls] or 'none'}", calls=[c.model_dump() for c in plan.calls],
         model=model)
    results, pending = await _run_calls(state, plan.calls)
    degraded = list(state.get("degraded", []))
    if any(r["status"] == "unavailable" for r in results):
        degraded.append("mcp")
    return {"tool_results": [*state.get("tool_results", []), *results], "pending_approval": pending,
            "degraded": degraded, "completed": [*state.get("completed", []), "tools"]}


@node("human_approval", "waiting for a human decision on a privileged action", critical=True)
async def human_approval(state: AgentState) -> dict:
    pending = state["pending_approval"]
    user = state["user"]
    decision = interrupt({"type": "approval_required", "tool": pending["tool"], "args": pending["args"],
                          "reason": pending.get("reason", ""),
                          "message": f"Approve execution of '{pending['tool']}'?"})
    approved = bool(decision.get("approved")) if isinstance(decision, dict) else bool(decision)
    approver = decision.get("approver", user["user_id"]) if isinstance(decision, dict) else user["user_id"]
    await get_audit().record(approver, user["role"], f"approval:{pending['tool']}",
                             "approved" if approved else "rejected", args=pending["args"],
                             comment=(decision or {}).get("comment", "") if isinstance(decision, dict) else "")
    emit("approval", f"Action {'approved' if approved else 'rejected'} by {approver}", approved=approved)
    if approved:
        results, _ = await _run_calls(state, [ToolCall(**pending)], approved=True)
    else:
        results = [{"tool": pending["tool"], "ok": False, "status": "rejected_by_human",
                    "error": "a human reviewer rejected this action", "args": pending["args"]}]
    return {"tool_results": [*state.get("tool_results", []), *results], "pending_approval": None}
