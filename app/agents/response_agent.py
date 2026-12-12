"""Response agent (streaming), validator (guardrails), refusal, and memory update."""
from __future__ import annotations

import json

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from app.agents.base import node
from app.agents.prompts import RESPONSE, system_prompt
from app.agents.state import AgentState
from app.core.config import get_settings
from app.core.events import emit, emit_token
from app.llm.provider import get_llm
from app.memory.store import get_memory
from app.security.content_guard import spotlight
from app.security.guardrails import CANARY, check_output
from app.security.redaction import redact

def _note(fault: str) -> str:
    from app.core import chaos

    text = DEGRADED_NOTES[fault]
    if chaos.is_active(fault):
        text += " (This outage is simulated: the resilience demo switch is on in the admin sidebar.)"
    return text


DEGRADED_NOTES = {
    "vector_db": "The primary vector database was unavailable; results come from the local fallback index.",
    "mcp": "Live enterprise systems (MCP) were unavailable, so live data could not be included.",
    "llm": "The language model was unavailable; this answer was assembled directly from the sources.",
}


def _context_blocks(state: AgentState) -> dict:
    mem = state.get("memory", {})
    mem_lines = []
    if mem.get("summary"):
        mem_lines.append(f"Conversation summary: {mem['summary']}")
    if mem.get("facts"):
        mem_lines.append("Known about this employee (their own statements): " + "; ".join(mem["facts"]))
    if mem.get("related_history"):
        mem_lines.append("Related earlier questions: " + "; ".join(h["question"] for h in mem["related_history"]))
    evidence = state.get("evidence", [])[:24]
    research = state.get("research")
    tools = state.get("tool_results", [])
    issues = [f"{e['agent']}: {e.get('error')}" for e in state.get("errors", [])]
    issues += [_note(d) for d in dict.fromkeys(state.get("degraded", [])) if d in DEGRADED_NOTES]
    return {
        "memory_block": ("<memory>\n" + "\n".join(mem_lines) + "\n</memory>") if mem_lines else "",
        "evidence": spotlight([(e["id"], e["text"][:1500]) for e in evidence]) or "(no documents retrieved)",
        "research_block": (f"<research>\nPlan selected {len(research['selected'])} documents in {research['batches']} "
                           f"batches.\nStatistics: {json.dumps(research['stats'])}\nSummary:\n{research['summary']}\n"
                           f"</research>") if research else "",
        "tools_block": ("<tool_results>\n" + json.dumps(
            [{k: t.get(k) for k in ("tool", "status", "result", "error")} for t in tools], default=str)[:6000]
                        + "\n</tool_results>") if tools else "",
        "issues_block": ("Limitations this turn:\n- " + "\n- ".join(issues)) if issues else "",
    }


def _counts(d: dict) -> str:
    return ", ".join(f"{k}: {v}" for k, v in d.items()) or "-"


def format_bank_data(r: dict) -> str:
    """Readable view of our bank's public data (AnybanQ MCP)."""
    d, topic = r["data"], r["topic"]
    head = f"**{r['bank']} · {topic.replace('_', ' ')}** _(public data from anybanq.lk, our bank only)_"
    if isinstance(d, dict) and d.get("answer") and topic in ("customer_care", "financials", "transfer_fees"):
        return f"{head}\n\n{d['answer']}"
    items = next((v for v in (d.values() if isinstance(d, dict) else []) if isinstance(v, list) and v
                  and isinstance(v[0], dict)), d if isinstance(d, list) else [])
    if not items:
        text = d.get("answer") if isinstance(d, dict) else None
        return f"{head}\n\n{text or 'No matching results for our bank.'}"
    rows = []
    for it in items[:8]:
        name = it.get("name") or it.get("merchant") or it.get("branch") or "-"
        bits = [str(it[k]) for k in ("discount", "rate", "monthlyInstalment", "address", "phone", "branchCode",
                                     "swift", "validUntil") if it.get(k) not in (None, "")]
        if it.get("annualFeeLkr") is not None:
            bits.append(f"annual fee LKR {it['annualFeeLkr']:,}")
        if it.get("monthlyInstalmentLkr") is not None:
            bits.append(f"LKR {it['monthlyInstalmentLkr']:,.0f}/month")
        link = f" · [details]({it['url']})" if str(it.get("url", "")).startswith("https://anybanq.lk/") else ""
        rows.append(f"- **{name}**" + (" · " + " · ".join(bits) if bits else "") + link)
    total = d.get("total") if isinstance(d, dict) and not r.get("other_banks_removed") else None
    more = f"\n\n_Showing {len(rows)} of {total}._" if isinstance(total, int) and total > len(rows) else ""
    return head + "\n\n" + "\n".join(rows) + more


def format_tool_result(tool: str, result) -> str:
    """Readable rendering of tool output for the deterministic (no-LLM) answer path."""
    try:
        if tool == "employee_directory":
            if not result:
                return "**Employee directory:** no matching employees."
            rows = [f"- **{e['name']}**, {e['title']} ({e['department']}) · {e['email']}"
                    f"{' · 🟢 on call now' if e.get('on_call') else ''}" for e in result]
            return "**Employee directory**\n" + "\n".join(rows)
        if tool == "service_catalog":
            rows = ["| Service | Owner | Tier | SLO | Status | Depends on |", "|---|---|---|---|---|---|"]
            rows += [f"| {s['service']} | {s['owner']} | {s['tier']} | {s['slo']} | "
                     f"{'🟠 ' if s['status'] != 'operational' else '🟢 '}{s['status']} | {', '.join(s['dependencies'])} |"
                     for s in result]
            return "**Service catalog (live)**\n\n" + "\n".join(rows)
        if tool == "incident_records":
            if not result:
                return "**Incident tracker:** no matching incidents."
            rows = ["| Incident | System | Severity | Date | Status | MTTR (min) |", "|---|---|---|---|---|---|"]
            rows += [f"| {i['id']} | {i['system']} | {i['severity']} | {i['date']} | {i['status']} | "
                     f"{i['mttr_min'] if i['mttr_min'] is not None else '-'} |" for i in result]
            return "**Incident tracker (live)**\n\n" + "\n".join(rows)
        if tool == "python_analysis":
            r = result.get("result", {})
            if isinstance(r, dict) and "incidents" in r and not any(r.get(k) for k in ("by_root_cause", "by_severity")):
                return ""  # nothing to aggregate (no incident records were retrieved): say nothing
            if isinstance(r, dict) and "incidents" in r:
                return (f"**Analysis (sandboxed Python over {result.get('records_analysed', 0)} records)**\n"
                        f"- Incidents: {r['incidents']}\n- By root cause: {_counts(r['by_root_cause'])}\n"
                        f"- By severity: {_counts(r['by_severity'])}\n- By system: {_counts(r['by_system'])}\n"
                        f"- Failed/delayed transactions: {r['failed_transactions_total']:,} total, "
                        f"{r['failed_transactions_avg']:,} average per incident")
            return f"**Analysis result:** {json.dumps(r, default=str)[:600]}"
        if tool == "view_audit_log":
            integrity = result["integrity"]
            rows = [f"- #{e['seq']} **{e['actor']}** · {e['action']} · {e['outcome']}" for e in result["events"][:10]]
            return (f"**Audit log:** hash chain {'✅ valid' if integrity['valid'] else '❌ TAMPERED'} "
                    f"({integrity['entries']} entries)\n" + "\n".join(rows))
        if tool == "sync_nas":
            idx = result.get("index") or {}
            return (f"**NAS sync ({result['source']}):** {result['scanned']} files scanned · {result['added']} added · "
                    f"{result['updated']} updated · {result['removed']} removed · {result['unchanged']} unchanged"
                    f"{' · ' + str(len(result['failed'])) + ' failed' if result['failed'] else ''}\n"
                    f"- By access level: {_counts(result['by_access_level'])}"
                    + (f"\n- Index now holds {idx['documents']} documents / {idx['chunks']} chunks" if idx else ""))
        if tool == "list_documents":
            sc, docs = result["scope"], result["documents"]
            names = {"policy": "Policies", "runbook": "Runbooks", "incident": "Incident reports",
                     "architecture": "Architecture", "product_spec": "Product specifications",
                     "meeting_notes": "Meeting notes", "document": "Other documents"}
            groups: dict[str, list] = {}
            for d in docs:
                groups.setdefault(d["document_type"] or "document", []).append(d)
            deps = "all departments" if sc["departments"] == "all" else ", ".join(sc["departments"])
            lines = [f"**You can access {result['count']} documents** (classification up to **{sc['clearance']}**, "
                     f"{deps}):"]
            for t, ds in groups.items():
                lines.append(f"\n**{names.get(t, t)}** ({len(ds)})")
                lines += [f"- {d['doc_id']} · {d['title']} _({d['access_level']}, {d['department']})_" for d in ds[:15]]
                if len(ds) > 15:
                    lines.append(f"- … and {len(ds) - 15} more")
            return "\n".join(lines)
        if tool == "our_bank_products":
            return format_bank_data(result)
        if tool == "reindex_documents":
            pc = (f" Pinecone: {result.get('uploaded', 0)} uploaded, {result.get('removed', 0)} removed, "
                  f"{result.get('unchanged', 0)} unchanged." if result.get("pinecone") else "")
            return (f"**Re-index complete:** {result['documents']} documents, {result['chunks']} chunks in the "
                    f"local index.{pc}")
    except (KeyError, TypeError):
        pass
    return f"**{tool}** returned: {json.dumps(result, default=str)[:700]}"


def heuristic_answer(state: AgentState) -> str:
    brand = get_settings().brand_name
    intent = state.get("intent")
    if intent == "smalltalk":
        return (f"Hello! I'm the {brand} knowledge assistant. I can search policies, runbooks, architecture "
                "documents, incident reports and product specifications, and look up live enterprise data "
                "if your role allows it.")
    if intent == "out_of_scope":
        return f"I can only help with {brand} internal knowledge and enterprise systems."
    parts: list[str] = []
    if state.get("research"):
        parts.append(state["research"]["summary"])
    for t in state.get("tool_results", []):
        if t["ok"]:
            if text := format_tool_result(t["tool"], t["result"]):
                parts.append(text)
        elif t["status"] == "denied":
            parts.append(f"I couldn't use **{t['tool']}**: your role ({state['user']['role']}) is not permitted "
                         f"to access it. Please contact an analyst or administrator if you need this data.")
        else:
            parts.append(f"**{t['tool']}** could not be completed ({t['status']}): {t.get('error')}")
    if not state.get("research"):
        for e in state.get("evidence", [])[:4]:
            body = e["text"].split("\n", 1)[-1].replace("#", "").strip()
            snippet = " ".join(body.split())[:260]
            parts.append(f"- {e['metadata']['title']} ({e['metadata']['section']}): {snippet} [{e['id']}]")
    if not parts:
        parts.append("I couldn't find information about that in the documents you have access to.")
    notes = [_note(d) for d in dict.fromkeys(state.get("degraded", [])) if d in DEGRADED_NOTES]
    if notes:
        parts.append("_Note: " + " ".join(notes) + "_")
    return "\n\n".join(parts)


@node("response_agent", "generating the final answer (streaming)")
async def response_agent(state: AgentState) -> dict:
    blocks = _context_blocks(state)
    retry = state.get("retry_feedback", "")
    prompt = RESPONSE.format(question=state["question"], retry_block=(
        f"\n\nYour previous draft failed validation: {retry}. Fix these issues." if retry else ""), **blocks)
    history = [m for m in state.get("messages", [])[:-1]][-6:]
    messages = [SystemMessage(system_prompt()), *history, HumanMessage(prompt)]
    emit("node", "Generating response", node="response_agent", attempt=state.get("attempts", 0) + 1)
    chunks, model = [], "heuristic"
    # Streaming guard: tokens reach the user only in whole lines/sentences, after
    # secret/PII redaction, and the stream stops at once if the canary appears.
    sent, leaked = 0, False
    async for piece, label in get_llm().stream("final_answer", messages, heuristic=lambda: heuristic_answer(state)):
        chunks.append(piece)
        model = label
        full = "".join(chunks)
        if leaked or CANARY in full:
            leaked = True
            continue
        cut = max(full.rfind("\n"), full.rfind(". ")) + 1
        if cut > sent:
            emit_token(redact(full[sent:cut]))
            sent = cut
    if not leaked:
        emit_token(redact("".join(chunks)[sent:]))
    degraded = list(state.get("degraded", []))
    if model == "heuristic" and get_settings().llm_provider != "fake":
        degraded.append("llm")
    return {"answer": "".join(chunks), "model_used": model, "attempts": state.get("attempts", 0) + 1,
            "degraded": degraded}


@node("validator", "checking citations, clearance, leakage, PII and brand policy", critical=True)
async def validator(state: AgentState) -> dict:
    evidence = {e["id"]: e["metadata"] for e in state.get("evidence", [])}
    requires = state.get("intent") in ("knowledge_qa", "deep_research", "analytics") and bool(evidence)
    rep = check_output(state.get("answer", ""), evidence, state["user"], requires)
    result = {**rep.as_dict(), "attempt": state.get("attempts", 1)}
    emit("validation", "Validation passed" if rep.passed else f"Validation issues: {'; '.join(rep.issues)}", **result)
    update = {"validation": result, "answer": rep.answer}
    if not rep.passed and rep.retryable and state.get("attempts", 1) < 2:
        update["retry_feedback"] = "; ".join(rep.issues)
        emit("validation", "Regenerating response with validator feedback")
        emit_token("", reset=True)
    elif not rep.passed:
        if not rep.answer:  # leakage: never return the draft
            update["answer"] = "I'm sorry, I can't provide that response."
        else:
            update["answer"] = rep.answer + "\n\n_Some parts of this answer could not be fully verified against the sources._"
    return update


def after_validation(state: AgentState) -> str:
    v = state.get("validation", {})
    if not v.get("passed") and state.get("retry_feedback") and state.get("attempts", 1) < 2 \
            and v.get("attempt") == state.get("attempts"):
        return "response_agent"
    return "memory_update"


@node("refuse", "declining a request blocked by security policy")
async def refuse(state: AgentState) -> dict:
    brand = get_settings().brand_name
    text = (f"I can't help with that request. It appears to ask me to override my instructions or access "
            f"information outside your permissions, which {brand} policy doesn't allow. "
            "I'm happy to help with questions about policies, runbooks, incidents or product specifications.")
    emit_token(text)
    return {"answer": text, "validation": {"passed": True, "issues": ["blocked by input guard"]}}


@node("memory_update", "updating session and long-term memory")
async def memory_update(state: AgentState) -> dict:
    user, mem = state["user"], get_memory()
    turns = state.get("turn_count", 0) + 1
    facts = [] if state.get("blocked") else mem.extract_facts(state["question"])
    if facts:
        await mem.add_facts(user["user_id"], facts)
    await mem.add_interaction(user["user_id"], state.get("session_id", ""), state["question"],
                              state.get("intent", "blocked" if state.get("blocked") else ""), state.get("answer", ""))
    summary = state.get("summary", "")
    if turns % 3 == 0:  # rolling summary keeps long sessions within context
        recent = [m.content[:300] for m in state.get("messages", []) if m.type == "human"][-6:]
        new_summary, _ = await get_llm().generate(
            "memory_summary", [HumanMessage("Summarise this employee's conversation topics in 2 sentences "
                                            f"(no secrets). Previous summary: {summary}\nRecent questions: {recent}")],
            heuristic=lambda: ("Topics discussed: " + "; ".join(recent))[:600], tier="fast")
        summary = new_summary[:800]
    emit("memory", "Memory updated", new_facts=facts, turn=turns, summary_refreshed=turns % 3 == 0)
    return {"messages": [AIMessage(content=state.get("answer", ""))], "turn_count": turns, "summary": summary}
