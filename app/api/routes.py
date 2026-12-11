"""HTTP API: auth, streaming chat (SSE), human approval, feedback, admin, health."""
from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator

from fastapi import APIRouter, Depends, Request
from langgraph.types import Command
from sse_starlette.sse import EventSourceResponse

import app as app_pkg
from app import agents, api, ingestion, llm, mcp_server, memory, retrieval, security, tools
from app.agents.supervisor import heuristic_route
from app.api.deps import current_principal, require_role
from app.api.schemas import ChaosRequest, ChatRequest, FeedbackRequest, LoginRequest, ResumeRequest, TokenResponse
from app.core import chaos
from app.core.config import get_settings
from app.core.modules import check_compatibility
from app.core.logging import get_logger
from app.core.observability import send_feedback, tracer_callbacks
from app.memory.store import get_memory
from app.security.audit import get_audit
from app.security.auth import Principal, authenticate, issue_token, revoke, revoke_user
from app.security.sessions import fingerprint, sessions
from app.security.guardrails import CITATION_RE
from app.security.rate_limit import limiter
from app.security.rbac import Role

log = get_logger(__name__)
router = APIRouter()
INTENT_COST = {"deep_research": 3.0, "analytics": 2.0}


def _graph(request: Request):
    return request.app.state.graph


def _thread(p: Principal, session_id: str) -> str:
    # sessions are namespaced by the authenticated user: no cross-user access
    return f"{p.user_id}:{session_id}"


# ---------------------------------------------------------------- auth
@router.post("/auth/login", response_model=TokenResponse, tags=["auth"])
async def login(body: LoginRequest, request: Request):
    ip = request.client.host if request.client else "unknown"
    await limiter.check(f"login:{ip}", "viewer", 1.0)  # throttles credential stuffing per source
    try:
        p = authenticate(body.username, body.password)
    except Exception:
        await get_audit().record(body.username, "-", "login", "failed", ip=ip)
        raise
    await get_audit().record(p.user_id, p.role.value, "login", "success", ip=ip)
    token = issue_token(p, fingerprint(request.headers.get("user-agent")))
    return TokenResponse(access_token=token, user=p.as_dict())


@router.post("/auth/logout", tags=["auth"])
async def logout(request: Request, p: Principal = Depends(current_principal)):
    revoke(request.headers["authorization"].split(" ", 1)[1])
    await get_audit().record(p.user_id, p.role.value, "logout", "success")
    return {"ok": True}


@router.get("/auth/me", tags=["auth"])
async def me(p: Principal = Depends(current_principal)):
    from app.security.rbac import DATA_CLEARANCE, TOOL_PERMISSIONS

    return {**p.as_dict(), "data_clearance": DATA_CLEARANCE[p.role], "tools": sorted(TOOL_PERMISSIONS[p.role])}


# ---------------------------------------------------------------- chat
async def _stream(graph, inp, config: dict, run_id: str) -> AsyncIterator[dict]:
    yield {"event": "start", "data": json.dumps({"run_id": run_id})}
    interrupted = False
    try:
        async for mode, chunk in graph.astream(inp, config, stream_mode=["custom", "updates"]):
            if mode == "custom":
                yield {"event": "token" if chunk.get("type") == "token" else "activity",
                       "data": json.dumps(chunk, default=str)}
            elif isinstance(chunk, dict) and "__interrupt__" in chunk:
                interrupted = True
                yield {"event": "approval_required", "data": json.dumps(chunk["__interrupt__"][0].value, default=str)}
        state = (await graph.aget_state(config)).values
        if not interrupted:
            answer = state.get("answer", "")
            research = state.get("research") or {}
            yield {"event": "final", "data": json.dumps({
                "run_id": run_id, "answer": answer, "intent": state.get("intent"),
                "citations": [{"id": e["id"], "title": e["metadata"].get("title"), "section": e["metadata"].get("section"),
                               "access_level": e["metadata"].get("access_level")}
                              for e in state.get("evidence", []) if e["id"] in set(CITATION_RE.findall(answer))],
                "validation": state.get("validation", {}), "model": state.get("model_used"),
                "degraded": sorted(set(state.get("degraded", []))), "errors": state.get("errors", []),
                "research": {k: research.get(k) for k in ("plan_code", "selected", "stats", "batches")} if research else None,
            }, default=str)}
    except Exception as exc:  # never leak internals to the client
        log.exception("chat.stream_failed")
        yield {"event": "error", "data": json.dumps({"message": "The assistant hit an unexpected error. "
                                                                "Please try again.", "code": type(exc).__name__})}
    yield {"event": "end", "data": "{}"}


def _config(p: Principal, session_id: str, run_id: str, intent_hint: str) -> dict:
    return {"configurable": {"thread_id": _thread(p, session_id)}, "run_id": run_id, "run_name": "chat_turn",
            "recursion_limit": 40, "callbacks": tracer_callbacks(),
            "tags": [f"role:{p.role.value}", f"intent:{intent_hint}"],
            "metadata": {"user_id": p.user_id, "role": p.role.value, "session_id": session_id}}


@router.post("/chat/stream", tags=["chat"])
async def chat_stream(body: ChatRequest, request: Request, p: Principal = Depends(current_principal)):
    intent_hint = heuristic_route(body.message).intent
    await limiter.check(p.user_id, p.role.value, INTENT_COST.get(intent_hint, 1.0))
    run_id = str(uuid.uuid4())
    inp = {"question": body.message, "user": p.as_dict(), "session_id": body.session_id}
    return EventSourceResponse(_stream(_graph(request), inp, _config(p, body.session_id, run_id, intent_hint), run_id))


@router.post("/chat/resume", tags=["chat"])
async def chat_resume(body: ResumeRequest, request: Request, p: Principal = Depends(require_role(Role.ADMIN))):
    """Human-in-the-loop decision. Only administrators may approve privileged actions."""
    await limiter.check(p.user_id, p.role.value, 1.0)
    run_id = str(uuid.uuid4())
    cmd = Command(resume={"approved": body.approved, "approver": p.user_id, "comment": body.comment})
    return EventSourceResponse(_stream(_graph(request), cmd, _config(p, body.session_id, run_id, "approval"), run_id))


@router.get("/chat/{session_id}/history", tags=["chat"])
async def history(session_id: str, request: Request, p: Principal = Depends(current_principal)):
    state = (await _graph(request).aget_state({"configurable": {"thread_id": _thread(p, session_id)}})).values
    return {"messages": [{"role": m.type, "content": m.content} for m in state.get("messages", [])],
            "summary": state.get("summary", "")}


@router.post("/feedback", tags=["feedback"])
async def feedback(body: FeedbackRequest, p: Principal = Depends(current_principal)):
    await get_memory().add_feedback(body.run_id, p.user_id, body.session_id, body.score, body.comment)
    sent = send_feedback(body.run_id, 1 if body.score > 0 else 0, body.comment)
    return {"ok": True, "langsmith": sent}


@router.delete("/memory", tags=["memory"])
async def forget_me(p: Principal = Depends(current_principal)):
    """Right to be forgotten: erase this user's long-term memory."""
    await get_memory().forget_user(p.user_id)
    await get_audit().record(p.user_id, p.role.value, "memory_erased", "success")
    return {"ok": True}


# ---------------------------------------------------------------- admin
@router.get("/admin/audit", tags=["admin"])
async def audit(limit: int = 50, p: Principal = Depends(require_role(Role.ADMIN))):
    a = get_audit()
    return {"integrity": a.verify(), "events": a.tail(min(max(limit, 1), 200))}


@router.post("/admin/chaos", tags=["admin"])
async def set_chaos(body: ChaosRequest, p: Principal = Depends(require_role(Role.ADMIN))):
    if body.fault == "all":
        chaos.disable()
    elif body.enabled:
        chaos.enable(body.fault)
    else:
        chaos.disable(body.fault)
    await get_audit().record(p.user_id, p.role.value, "chaos", "changed", fault=body.fault, enabled=body.enabled)
    return {"active_faults": chaos.active()}


@router.post("/admin/sessions/{user_id}/revoke", tags=["admin"])
async def revoke_sessions(user_id: str, p: Principal = Depends(require_role(Role.ADMIN))):
    """Immediately sign a user out everywhere (e.g. a lost laptop or a role change)."""
    ended = revoke_user(user_id)
    await get_audit().record(p.user_id, p.role.value, "sessions_revoked", "success", target=user_id, ended=ended)
    return {"user_id": user_id, "sessions_ended": ended}


@router.get("/admin/feedback", tags=["admin"])
async def feedback_stats(p: Principal = Depends(require_role(Role.ADMIN, Role.ANALYST))):
    return await get_memory().feedback_stats()


@router.get("/", include_in_schema=False)
async def root():
    return {"service": "Enterprise AI Assistant API", "ui": "http://localhost:8501", "docs": "/docs", "health": "/health"}


@router.get("/health", tags=["ops"])
async def health(request: Request):
    s = get_settings()
    return {
        "status": "ok",
        "modules": {m.__name__.split(".")[-1]: m.__version__ for m in
                    (agents, retrieval, ingestion, security, tools, memory, llm, mcp_server, api)},
        "llm_provider": s.llm_provider, "vector_backend": s.vector_backend, "embedding_provider": s.embedding_provider,
        "tracing": bool(tracer_callbacks()), "mcp_transport": s.mcp_transport, "active_faults": chaos.active(),
        "module_compatibility": check_compatibility() or "ok",
        "session_store": type(sessions.store).__name__, "rate_limit_store": type(limiter.store).__name__,
        "app": getattr(app_pkg, "__version__", "1.0.0"),
    }
