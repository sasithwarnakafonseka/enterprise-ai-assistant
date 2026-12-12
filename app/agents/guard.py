"""Input guard and memory loading - the first two nodes of every turn."""
from __future__ import annotations

from langchain_core.messages import HumanMessage

from app.agents.base import node
from app.agents.state import PER_TURN_DEFAULTS, AgentState
from app.core.errors import InvalidRequestError
from app.core.events import emit
from app.memory.store import get_memory
from app.security.audit import get_audit
from app.security.guardrails import validate_input
from app.security.redaction import find_sensitive, redact


@node("input_guard", "validating input and scanning for prompt injection", critical=True)
async def input_guard(state: AgentState) -> dict:
    try:
        check = validate_input(state["question"])
    except InvalidRequestError as exc:  # fail closed
        emit("security", f"Invalid input rejected: {exc}")
        return {**PER_TURN_DEFAULTS, "blocked": True, "question": "[invalid input]",
                "messages": [HumanMessage(content="[invalid input]")]}
    risk = {"score": round(check.scan.risk, 2), "categories": check.scan.categories, "matches": check.scan.matches[:5]}
    # personal data never travels further: search, the model, memory and traces only see the redacted question
    text, found = check.text, find_sensitive(check.text)
    if found:
        text = redact(text)
        emit("security", f"Removed personal data from the question before processing: {', '.join(found)}",
             kinds=found)
    update = {**PER_TURN_DEFAULTS, "question": text, "input_risk": risk,
              "messages": [HumanMessage(content=text)]}
    if check.scan.blocked:
        user = state["user"]
        await get_audit().record(user["user_id"], user["role"], "prompt_injection_blocked", "blocked", **risk)
        emit("security", "Request blocked: prompt-injection / exfiltration attempt", **risk)
        update["blocked"] = True
    elif check.scan.suspicious:
        emit("security", "Suspicious phrasing detected - continuing with heightened guardrails", **risk)
    else:
        emit("validation", "Input validated", risk=risk["score"])
    return update


@node("load_memory", "loading session context and long-term memory")
async def load_memory(state: AgentState) -> dict:
    user = state["user"]
    recalled = await get_memory().recall(user["user_id"], state["question"], state.get("session_id", ""))
    history = [m for m in state.get("messages", [])[:-1]][-6:]
    mem = {"summary": state.get("summary", ""), "facts": recalled["facts"],
           "related_history": recalled["related_history"], "recent_turns": len(history) // 2}

    # follow-up resolution: short, referential questions are expanded with the previous user turn
    q = state["question"]
    standalone = q
    prev_user = [m.content for m in history if m.type == "human"]
    referential = {"it", "that", "those", "them", "this", "these", "they", "its", "their"}
    if prev_user and len(q.split()) <= 12 and referential & set(q.lower().replace("?", " ").split()):
        standalone = f"{q} (follow-up to: {prev_user[-1]})"
    emit("memory", "Memory loaded", facts=len(mem["facts"]), related=len(mem["related_history"]),
         session_turns=mem["recent_turns"], has_summary=bool(mem["summary"]),
         standalone_question=standalone if standalone != q else None)
    return {"memory": mem, "standalone_question": standalone}
