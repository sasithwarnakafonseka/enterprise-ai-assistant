"""HTTP API: auth, streaming chat (SSE), human approval, feedback, admin, health."""
from __future__ import annotations

import json
import time
import uuid
from collections.abc import AsyncIterator

from fastapi import APIRouter, Depends, Path, Request
from langgraph.types import Command
from sse_starlette.sse import EventSourceResponse

import app as app_pkg
from app.agents.supervisor import heuristic_route
from app.api.deps import current_principal, require_role
from app.api.schemas import (AccountCreate, AccountUpdate, ChaosRequest, ChatRequest, FeedbackRequest, LoginRequest,
                             PasswordChange, ResumeRequest, TokenResponse)
from app.core import chaos
from app.core.config import get_settings
from app.core.errors import AuthenticationError, AuthorizationError, InvalidRequestError
from app.core.modules import check_compatibility, registry as module_registry
from app.core.logging import get_logger
from app.core.observability import send_feedback, tracer_callbacks
from app.memory.store import get_memory
from app.security.accounts import get_accounts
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
    get_accounts().record_login(p.user_id, ip)
    token = issue_token(p, fingerprint(request.headers.get("user-agent")))
    acc = get_accounts().get(p.user_id)
    return TokenResponse(access_token=token, user={**p.as_dict(), "must_change_password": acc.must_change_password})


@router.post("/auth/change-password", tags=["auth"])
async def change_password(body: PasswordChange, request: Request, p: Principal = Depends(current_principal)):
    try:
        authenticate(p.user_id, body.current_password)
    except Exception:
        await get_audit().record(p.user_id, p.role.value, "password_change", "failed", reason="wrong current password")
        raise AuthenticationError("current password is incorrect") from None
    if body.new_password == body.current_password:
        raise InvalidRequestError("new password must differ from the current one")
    get_accounts().set_password(p.user_id, body.new_password)
    ended = revoke_user(p.user_id)  # sign out everywhere, then the client signs in again
    await get_audit().record(p.user_id, p.role.value, "password_change", "success", sessions_ended=ended)
    return {"ok": True, "sessions_ended": ended}


@router.post("/auth/logout", tags=["auth"])
async def logout(request: Request, p: Principal = Depends(current_principal)):
    revoke(request.headers["authorization"].split(" ", 1)[1])
    await get_audit().record(p.user_id, p.role.value, "logout", "success")
    return {"ok": True}


@router.get("/auth/me", tags=["auth"])
async def me(p: Principal = Depends(current_principal)):
    from app.security.rbac import TOOL_PERMISSIONS

    from app.security.knowledge import scope_for

    from app.security.accounts import get_accounts

    scope = scope_for(p.as_dict())
    acc = get_accounts().get(p.user_id)
    return {**p.as_dict(), "data_clearance": list(scope.levels), "knowledge": scope.as_dict(),
            "must_change_password": bool(acc and acc.must_change_password),
            "tools": sorted(TOOL_PERMISSIONS[p.role])}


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
    await get_audit().record(p.user_id, p.role.value, "chat_turn", "started", intent=intent_hint,
                             session=body.session_id, run_id=run_id, chars=len(body.message))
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


SESSION_ID = Path(pattern=r"^[A-Za-z0-9_-]{1,64}$")


@router.get("/chat/sessions", tags=["chat"])
async def my_conversations(p: Principal = Depends(current_principal)):
    """The signed-in user's own conversations (never anyone else's)."""
    return {"conversations": await get_memory().conversations(p.user_id)}


@router.get("/chat/sessions/{session_id}", tags=["chat"])
async def my_conversation(session_id: str = SESSION_ID, p: Principal = Depends(current_principal)):
    return {"session_id": session_id, "messages": await get_memory().conversation(p.user_id, session_id)}


@router.delete("/chat/sessions/{session_id}", tags=["chat"])
async def delete_my_conversation(session_id: str = SESSION_ID, p: Principal = Depends(current_principal)):
    n = await get_memory().delete_conversation(p.user_id, session_id)
    await get_audit().record(p.user_id, p.role.value, "conversation_deleted", "success", session_id=session_id,
                             turns=n)
    return {"deleted_turns": n}


@router.delete("/memory", tags=["memory"])
async def forget_me(p: Principal = Depends(current_principal)):
    """Right to be forgotten: erase this user's long-term memory."""
    await get_memory().forget_user(p.user_id)
    await get_audit().record(p.user_id, p.role.value, "memory_erased", "success")
    return {"ok": True}


# ---------------------------------------------------------------- admin
@router.get("/admin/audit", tags=["admin"])
async def audit(limit: int = 100, actor: str | None = None, action: str | None = None, outcome: str | None = None,
                since_hours: float | None = None, p: Principal = Depends(require_role(Role.ADMIN))):
    a = get_audit()
    since = time.time() - since_hours * 3600 if since_hours else None
    return {"integrity": a.verify(), "summary": a.summary(),
            "events": a.query(actor=actor, action=action, outcome=outcome, since=since, limit=limit)}


# ---------------------------------------------------------------- account management (admin)
async def _audit_admin(p: Principal, action: str, outcome: str, **detail) -> None:
    await get_audit().record(p.user_id, p.role.value, action, outcome, **detail)


@router.get("/admin/accounts", tags=["admin"])
async def list_accounts(p: Principal = Depends(require_role(Role.ADMIN))):
    return {"accounts": [{**a.public(), "active_sessions": sessions.active_count(a.username)}
                         for a in get_accounts().list()]}


@router.post("/admin/accounts", tags=["admin"])
async def create_account(body: AccountCreate, p: Principal = Depends(require_role(Role.ADMIN))):
    acc, temp = get_accounts().create(body.username, body.name, Role(body.role), body.department, p.user_id)
    await _audit_admin(p, "account_created", "success", target=acc.username, new_role=acc.role.value,
                       department=acc.department)
    # the temporary password is returned ONCE and never stored or logged in plain text
    return {"account": acc.public(), "temporary_password": temp}


@router.patch("/admin/accounts/{username}", tags=["admin"])
async def update_account(username: str, body: AccountUpdate, p: Principal = Depends(require_role(Role.ADMIN))):
    try:
        acc, changes = get_accounts().update(username, p.user_id, name=body.name,
                                             role=Role(body.role) if body.role else None,
                                             department=body.department, disabled=body.disabled,
                                             clearance=body.clearance, departments=body.departments,
                                             doc_types=body.doc_types)
    except (AuthorizationError, InvalidRequestError) as exc:
        await _audit_admin(p, "account_updated", "denied", target=username, reason=str(exc))
        raise
    ended = 0
    if any(c.startswith(("role", "disabled")) for c in changes):
        ended = revoke_user(username)  # new role or disabled: existing sessions end immediately
    await _audit_admin(p, "account_updated", "success", target=username, changes=changes, sessions_ended=ended)
    return {"account": acc.public(), "changes": changes, "sessions_ended": ended}


@router.post("/admin/accounts/{username}/reset-password", tags=["admin"])
async def reset_password(username: str, p: Principal = Depends(require_role(Role.ADMIN))):
    temp = get_accounts().reset_password(username)
    ended = revoke_user(username)
    await _audit_admin(p, "password_reset", "success", target=username, sessions_ended=ended)
    return {"username": username, "temporary_password": temp, "sessions_ended": ended}


@router.get("/admin/knowledge-options", tags=["admin"])
async def knowledge_options(p: Principal = Depends(require_role(Role.ADMIN))):
    from app.security.knowledge import DEPARTMENTS, DOC_TYPES
    from app.security.rbac import ACCESS_LEVELS, DATA_CLEARANCE

    return {"levels": ACCESS_LEVELS, "departments": DEPARTMENTS, "doc_types": DOC_TYPES,
            "role_max": {r.value: DATA_CLEARANCE[r][-1] for r in Role}}


@router.get("/admin/accounts/{username}/history", tags=["admin"])
async def account_history(username: str, limit: int = 100, p: Principal = Depends(require_role(Role.ADMIN))):
    acc = get_accounts().get(username)
    if acc is None:
        raise InvalidRequestError("no such account")
    events = get_audit().query(involving=username, limit=limit)
    logins = [e for e in events if e["action"] == "login"]
    await _audit_admin(p, "account_history_viewed", "success", target=username)
    return {
        "account": {**acc.public(), "active_sessions": sessions.active_count(username)},
        "stats": {"events": len(events), "logins_ok": sum(e["outcome"] == "success" for e in logins),
                  "logins_failed": sum(e["outcome"] == "failed" for e in logins),
                  "denied_or_blocked": sum(e["outcome"] in ("denied", "blocked", "rejected") for e in events),
                  "feedback": await get_memory().feedback_for(username)},
        "events": events,
        "questions": await get_memory().history(username, limit=50),
    }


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
        "modules": {name: meta["version"] for name, meta in module_registry().items()},
        "llm_provider": s.llm_provider, "vector_backend": s.vector_backend, "embedding_provider": s.embedding_provider,
        "tracing": bool(tracer_callbacks()), "mcp_transport": s.mcp_transport, "active_faults": chaos.active(),
        "module_compatibility": check_compatibility() or "ok",
        "session_store": type(sessions.store).__name__, "rate_limit_store": type(limiter.store).__name__,
        "app": getattr(app_pkg, "__version__", "1.0.0"),
    }
