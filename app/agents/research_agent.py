"""Research agent - Recursive Language Model (RLM) pattern.

Instead of stuffing whole documents into one context window:

  1. EXPLORE   the catalog (metadata only, role-filtered) and compute statistics
  2. PLAN      the LLM writes a Python search plan over `catalog`
  3. EXECUTE   the plan in the sandbox -> selected doc ids + focus sections
  4. RETRIEVE  only those sections (metadata-filtered hybrid search, per batch, concurrently)
  5. RECURSE   analyse(question, chunks, depth): if a batch exceeds the context
               budget it is split and each half is handed to a sub-agent call
               (depth-limited); leaves use the fast model
  6. AGGREGATE findings: exact counts in code, narrative synthesis by the LLM

Every step emits activity events so the recursion tree is visible in the UI
and in the LangSmith trace.
"""
from __future__ import annotations

import asyncio
import json
import re
from collections import Counter
from datetime import date, timedelta

from langchain_core.messages import HumanMessage, SystemMessage
from langsmith import traceable
from pydantic import BaseModel, Field

from app.agents.base import node
from app.agents.prompts import RLM_BATCH, RLM_PLANNER, RLM_SYNTHESIS, system_prompt
from app.agents.state import AgentState
from app.core.config import get_settings
from app.core.events import emit
from app.llm.provider import get_llm
from app.retrieval.hybrid import get_retriever
from app.security.content_guard import spotlight
from app.security.sandbox import run_sandboxed

CONTEXT_BUDGET_CHARS = 2400  # per leaf LLM call; small on purpose so recursion is visible


class Finding(BaseModel):
    doc_id: str
    category: str
    summary: str
    impact: str = ""


class BatchAnalysis(BaseModel):
    findings: list[Finding] = Field(default_factory=list)
    themes: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------- 1. explore
def catalog_stats(catalog: list[dict]) -> dict:
    return {
        "documents": len(catalog),
        "by_type": dict(Counter(d["document_type"] for d in catalog)),
        "by_department": dict(Counter(d["department"] for d in catalog)),
        "by_year": dict(Counter(d["created_date"][:4] for d in catalog)),
        "common_tags": [t for t, _ in Counter(t for d in catalog for t in (d.get("tags") or [])).most_common(15)],
    }


# ---------------------------------------------------------------- 2. plan
def heuristic_plan(question: str, filters: dict) -> str:
    q = question.lower()
    doc_type = filters.get("document_type", "incident")
    since = filters.get("created_after") or ((date.today() - timedelta(days=365)).isoformat()
                                             if any(k in q for k in ("last year", "past year", "12 months")) else "")
    topic = ""
    for word, tag in (("payment", "payments"), ("card", "payments"), ("atm", "retail"), ("mobile", "digital"),
                      ("swift", "treasury")):
        if word in q:
            topic = tag
            break
    sections = ["Root Cause", "Impact", "Action Items"] if doc_type == "incident" else ["Overview", "Summary", "Decisions"]
    lines = [f'docs = [d for d in catalog if d["document_type"] == "{doc_type}"]']
    if topic:
        lines.append(f'docs = [d for d in docs if "{topic}" in (d.get("tags") or []) or d["department"] == "{topic}"]')
    if since:
        lines.append(f'docs = [d for d in docs if d["created_date"] >= "{since}"]')
    lines += [
        'docs = sorted(docs, key=lambda d: d["created_date"])',
        'selected = [d["doc_id"] for d in docs]',
        f"result = {{\"selected\": selected, \"focus_sections\": {sections!r}, "
        f"\"rationale\": \"{doc_type} documents{' about ' + topic if topic else ''}{' since ' + since if since else ''}\"}}",
    ]
    return "\n".join(lines)


def _strip_fences(code: str) -> str:
    m = re.search(r"```(?:python)?\n(.*?)```", code, re.S)
    return (m.group(1) if m else code).strip()


# ---------------------------------------------------------------- 5. recursive analysis
def heuristic_batch(chunks: list[dict]) -> BatchAnalysis:
    by_doc: dict[str, list[dict]] = {}
    for c in chunks:
        by_doc.setdefault(c["metadata"]["doc_id"], []).append(c)
    findings = []
    for doc_id, cs in by_doc.items():
        meta = cs[0]["metadata"]
        rc = next((c for c in cs if c["metadata"]["section"] == "Root Cause"), cs[0])
        body = rc["text"].split("\n", 2)[-1].replace("## Root Cause", "").strip()
        first = re.split(r"(?<=\.)\s", body, maxsplit=1)[0]
        impact_c = next((c for c in cs if c["metadata"]["section"] == "Impact"), None)
        impact = ""
        if impact_c:
            m = re.search(r"transactions: ([\d,]+)", impact_c["text"])
            impact = f"{m.group(1)} failed/delayed transactions" if m else ""
        findings.append(Finding(doc_id=doc_id, category=meta.get("root_cause_category", "unknown"),
                                summary=first[:240], impact=impact))
    return BatchAnalysis(findings=findings, themes=sorted({f.category for f in findings}))


@traceable(name="rlm_analyse", run_type="chain")
async def analyse(question: str, chunks: list[dict], depth: int, path: str) -> BatchAnalysis:
    size = sum(len(c["text"]) for c in chunks)
    max_depth = get_settings().rlm_max_depth
    if size > CONTEXT_BUDGET_CHARS and depth < max_depth and len({c["metadata"]["doc_id"] for c in chunks}) > 1:
        docs = sorted({c["metadata"]["doc_id"] for c in chunks})
        half = len(docs) // 2
        left = [c for c in chunks if c["metadata"]["doc_id"] in docs[:half]]
        right = [c for c in chunks if c["metadata"]["doc_id"] in docs[half:]]
        emit("plan", f"RLM depth {depth}: batch {path} too large ({size} chars) → split into 2 sub-agents",
             depth=depth, batch=path, chars=size, action="recurse")
        a, b = await asyncio.gather(analyse(question, left, depth + 1, f"{path}.1"),
                                    analyse(question, right, depth + 1, f"{path}.2"))
        return BatchAnalysis(findings=a.findings + b.findings, themes=sorted(set(a.themes) | set(b.themes)))
    emit("plan", f"RLM depth {depth}: sub-agent analysing batch {path} ({len(chunks)} sections, {size} chars)",
         depth=depth, batch=path, chars=size, action="analyse")
    docs_text = spotlight([(c["id"], c["text"]) for c in chunks])
    result, model = await get_llm().structured(
        "rlm_batch_analysis", [SystemMessage(system_prompt()),
                               HumanMessage(RLM_BATCH.format(question=question, documents=docs_text))],
        BatchAnalysis, heuristic=lambda: heuristic_batch(chunks), tier="fast")
    allowed = {c["metadata"]["doc_id"] for c in chunks}
    result.findings = [f for f in result.findings if f.doc_id in allowed]  # no invented documents
    return result


# ---------------------------------------------------------------- node
@node("research_agent", "recursive multi-document investigation (RLM)")
async def research_agent(state: AgentState) -> dict:
    s = get_settings()
    question = state.get("standalone_question") or state["question"]
    user = state["user"]
    retriever = get_retriever()

    # 1. explore (role-filtered catalog: the planner cannot even see what the user may not read)
    catalog = retriever.catalog_for(user["role"])
    stats = catalog_stats(catalog)
    emit("plan", f"RLM explore: catalog of {len(catalog)} documents visible to role '{user['role']}'", stats=stats)

    # 2. plan
    prompt = RLM_PLANNER.format(n=len(catalog), stats=json.dumps(stats), today=date.today().isoformat(),
                                question=question)
    code, model = await get_llm().generate(
        "rlm_plan", [SystemMessage(system_prompt()), HumanMessage(prompt)],
        heuristic=lambda: heuristic_plan(question, state.get("filters", {})))
    code = _strip_fences(code)
    emit("plan", "RLM plan generated (Python search plan)", code=code, model=model)

    # 3. execute plan in sandbox (fallback to heuristic plan if the LLM's code is rejected/fails)
    out = None
    for attempt_code in (code, heuristic_plan(question, state.get("filters", {}))):
        try:
            out = await run_sandboxed(attempt_code, {"catalog": catalog}, timeout=10)
            if out.get("ok") and isinstance(out.get("result"), dict) and out["result"].get("selected"):
                code = attempt_code
                break
        except Exception as exc:
            emit("error", f"Plan rejected by sandbox: {exc}")
        out = None
    if not out:
        raise RuntimeError("could not produce an executable research plan")
    plan = out["result"]
    visible = {d["doc_id"] for d in catalog}
    selected = [d for d in plan["selected"] if d in visible][: s.rlm_max_docs]
    focus = [str(x) for x in plan.get("focus_sections", [])][:6] or ["Summary"]
    emit("plan", f"RLM plan executed: {len(selected)} documents selected, sections {focus}",
         selected=selected, focus_sections=focus, rationale=plan.get("rationale", ""))

    # 4. targeted retrieval, batched + concurrent
    bs = s.rlm_batch_size
    batches = [selected[i:i + bs] for i in range(0, len(selected), bs)]

    async def fetch(batch: list[str]):
        res = await retriever.search(f"{question} {' '.join(focus)}", user["role"],
                                     filters={"doc_id": {"$in": batch}, "section": {"$in": focus}},
                                     top_k=len(batch) * len(focus), rerank=False)
        return [h.to_dict() for h in res.hits], res.degraded

    fetched = await asyncio.gather(*[fetch(b) for b in batches])
    chunks = [c for hits, _ in fetched for c in hits]
    degraded = any(d for _, d in fetched)
    emit("retrieval", f"RLM retrieved {len(chunks)} targeted sections in {len(batches)} batches", batches=len(batches))

    # 5. recursive analysis per batch (sub-agents), concurrently
    analyses = await asyncio.gather(*[
        analyse(question, [c for c in chunks if c["metadata"]["doc_id"] in b], 0, f"B{i + 1}")
        for i, b in enumerate(batches)])
    findings = [f for a in analyses for f in a.findings]

    # 6. aggregate: exact numbers in code, narrative by LLM
    meta_by_doc = {c["metadata"]["doc_id"]: c["metadata"] for c in chunks}
    by_cat = Counter(f.category for f in findings)
    agg = {
        "documents_analysed": len(findings),
        "by_root_cause": dict(by_cat.most_common()),
        "recurring": {k: sorted(f.doc_id for f in findings if f.category == k) for k, v in by_cat.items() if v > 1},
        "by_severity": dict(Counter(meta_by_doc.get(f.doc_id, {}).get("severity", "n/a") for f in findings)),
        "by_system": dict(Counter(meta_by_doc.get(f.doc_id, {}).get("system", "n/a") for f in findings)),
        "period": [min((m["created_date"] for m in meta_by_doc.values()), default=""),
                   max((m["created_date"] for m in meta_by_doc.values()), default="")],
    }
    emit("plan", "RLM aggregate computed", stats=agg)
    findings_txt = "\n".join(f"- {f.doc_id} [{f.category}] {f.summary} ({f.impact})" for f in findings)
    summary, model = await get_llm().generate(
        "rlm_synthesis", [SystemMessage(system_prompt()),
                          HumanMessage(RLM_SYNTHESIS.format(question=question, stats=json.dumps(agg, indent=1),
                                                            findings=findings_txt))],
        heuristic=lambda: heuristic_synthesis(agg, findings, chunks))
    research = {"plan_code": code, "selected": selected, "focus_sections": focus, "batches": len(batches),
                "findings": [f.model_dump() for f in findings], "stats": agg, "summary": summary}
    evidence = list(state.get("evidence", []))
    known = {e["id"] for e in evidence}
    evidence += [c for c in chunks if c["id"] not in known]
    return {"research": research, "evidence": evidence,
            "degraded": [*state.get("degraded", []), *(["vector_db"] if degraded else [])],
            "completed": [*state.get("completed", []), "research"]}


def heuristic_synthesis(agg: dict, findings: list[Finding], chunks: list[dict]) -> str:
    rc_chunk = {c["metadata"]["doc_id"]: c["id"] for c in chunks if c["metadata"]["section"] == "Root Cause"}
    labels = {"capacity": "Database connection pool exhaustion", "certificate-management": "Expired TLS certificates",
              "resilience": "Retry storms against slow external gateways", "change-management": "Configuration drift"}
    lines = [f"Analysed {agg['documents_analysed']} incident reports ({agg['period'][0]} to {agg['period'][1]})."]
    for cat, docs in sorted(agg["recurring"].items(), key=lambda kv: -len(kv[1])):
        cites = " ".join(f"[{rc_chunk[d]}]" for d in docs[:3] if d in rc_chunk)
        lines.append(f"- {labels.get(cat, cat)}: {len(docs)} incidents ({', '.join(docs)}) {cites}")
    return "\n".join(lines)
