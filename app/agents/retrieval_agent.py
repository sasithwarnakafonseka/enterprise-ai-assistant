"""Retrieval agent: RAG via the Knowledge Search tool (so RBAC + audit apply)."""
from __future__ import annotations

from app.agents.base import node
from app.agents.state import AgentState
from app.tools import builtin  # noqa: F401  (registers tools)
from app.tools.registry import execute


@node("retrieval_agent", "hybrid search (dense + BM25) with metadata filters")
async def retrieval_agent(state: AgentState) -> dict:
    question = state.get("standalone_question") or state["question"]
    args = {"query": question[:300], "top_k": 6, **{k: v for k, v in state.get("filters", {}).items()
                                                      if k in ("document_type", "department", "created_after")}}
    outcome = await execute("knowledge_search", args, state["user"])
    evidence = list(state.get("evidence", []))
    degraded = list(state.get("degraded", []))
    errors = list(state.get("errors", []))
    if outcome.ok:
        hits = outcome.result["hits"]
        if not hits and len(args) > 2:  # filters too narrow -> retry unfiltered once
            outcome = await execute("knowledge_search", {"query": args["query"], "top_k": 6}, state["user"])
            hits = outcome.result["hits"] if outcome.ok else []
        known = {e["id"] for e in evidence}
        evidence += [h for h in hits if h["id"] not in known]
        if outcome.ok and outcome.result.get("degraded"):
            degraded.append("vector_db")
    else:
        errors.append({"agent": "retrieval_agent", "error": outcome.error, "status": outcome.status})
    return {"evidence": evidence, "degraded": degraded, "errors": errors,
            "completed": [*state.get("completed", []), "retrieval"]}
