"""Streamlit chat UI with a real-time Agent Activity panel.

Talks to the API only over HTTP (SSE for streaming) - the UI holds no secrets
and has no direct access to models, vector DB or tools.
"""
from __future__ import annotations

import json
import os
import re
import time
import uuid

import httpx
import streamlit as st

API = os.getenv("API_URL", "http://localhost:8000")
ICONS = {"node": "🧩", "tool": "🛠️", "retrieval": "🔎", "memory": "🧠", "validation": "✅", "security": "🛡️",
         "plan": "🗺️", "error": "⚠️", "approval": "✋"}

st.set_page_config(page_title="Enterprise AI Assistant", page_icon="🏦", layout="wide")
ss = st.session_state
ss.setdefault("token", None)
ss.setdefault("user", None)
ss.setdefault("session_id", uuid.uuid4().hex[:12])
ss.setdefault("chat", [])          # [{role, content, run_id?, meta?}]
ss.setdefault("activity", [])      # events of the latest turn
ss.setdefault("pending", None)     # approval request


# ---------------------------------------------------------------- browser session cookie
# The browser keeps ONLY the opaque session id, so a page refresh does not sign you out. Everything about the
# user (identity, role, knowledge access, expiry) stays on the server and is re-checked on every request;
# sign-out, expiry or an administrator's "sign out everywhere" ends the session on the server immediately.
COOKIE = "eaa_sid"
COOKIE_MAX_AGE = int(os.getenv("SESSION_COOKIE_MAX_AGE", str(8 * 3600)))  # never longer than the server session


CHAT_COOKIE = "eaa_chat"  # which conversation is open (not secret: useless without a valid session)


def _write_cookie(value: str, max_age: int, name: str = COOKIE) -> None:
    import streamlit.components.v1 as components

    components.html(
        "<script>(function(){var d=window.parent.document;var secure=window.parent.location.protocol==='https:';"
        f"d.cookie={json.dumps(name)}+'='+encodeURIComponent({json.dumps(value)})+"
        f"'; Path=/; Max-Age={int(max_age)}; SameSite=Strict'+(secure?'; Secure':'');}})();</script>",
        height=0)


def remember_session(token: str) -> None:
    _write_cookie(token, COOKIE_MAX_AGE)


def forget_session(message: str = "") -> None:
    """Sign out in this tab. The cookies are cleared on the next run (which also draws the login form), and the
    cookie values Streamlit captured when the tab opened are never used again in this tab."""
    ss.token, ss.user = None, None
    ss.no_cookie_restore = True
    ss.clear_cookies_pending = True
    ss.chat, ss.activity, ss.pending = [], [], None
    if message:
        ss.flash = message


def open_conversation(session_id: str) -> None:
    """Load one of my conversations from the server and continue it."""
    r = api("GET", f"/chat/sessions/{session_id}")
    msgs = r.json().get("messages", []) if r.status_code == 200 else []
    ss.session_id, ss.activity, ss.pending = session_id, [], None
    ss.chat = [m for turn in msgs for m in ({"role": "user", "content": turn["question"]},
                                            {"role": "assistant", "content": turn["answer"]})]
    ss.chat_cookie_pending = session_id


ss.setdefault("no_cookie_restore", False)
if ss.pop("clear_cookies_pending", False):
    _write_cookie("", 0)
    _write_cookie("", 0, CHAT_COOKIE)
if not ss.token and not ss.no_cookie_restore and (saved := st.context.cookies.get(COOKIE)):
    ss.token = saved  # validated against the server just below; an invalid id is discarded


def api(method: str, path: str, **kw):
    headers = {"Authorization": f"Bearer {ss.token}"} if ss.token else {}
    return httpx.request(method, f"{API}{path}", headers=headers, timeout=60, **kw)


# ---------------------------------------------------------------- sidebar
with st.sidebar:
    st.title("🏦 Knowledge Assistant")
    if not ss.token:
        if msg := ss.pop("flash", None):
            st.info(msg)
        st.caption("Demo users: viewer / viewer123 · analyst / analyst123 · admin / admin123")
        with st.form("login"):
            u = st.text_input("Username")
            p = st.text_input("Password", type="password")
            if st.form_submit_button("Sign in"):
                r = api("POST", "/auth/login", json={"username": u, "password": p})
                if r.status_code == 200:
                    ss.token, ss.user = r.json()["access_token"], r.json()["user"]
                    ss.just_signed_in, ss.no_cookie_restore = True, False
                    st.rerun()
                st.error(r.json().get("message", "Login failed"))
        st.stop()

    r_me = api("GET", "/auth/me")
    if r_me.status_code != 200:  # session expired, revoked, or account disabled
        forget_session("Your session has ended. Please sign in again.")
        st.rerun()
    me = r_me.json()
    if ss.pop("just_signed_in", False):
        remember_session(ss.token)
    if not ss.get("history_restored"):  # after a refresh: reopen the conversation that was open
        ss.history_restored = True
        last = st.context.cookies.get(CHAT_COOKIE)
        if last and not ss.chat and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", last):
            open_conversation(last)
    if (sid := ss.pop("chat_cookie_pending", None)) is not None:
        _write_cookie(sid, COOKIE_MAX_AGE, CHAT_COOKIE)
    if ss.user is None:  # restored from the cookie after a refresh
        ss.user = {k: me.get(k) for k in ("user_id", "name", "role", "department")}
    ss.user["must_change_password"] = me.get("must_change_password", False)  # the server decides
    st.success(f"{me['name']} · **{me['role'].upper()}**")
    k = me.get("knowledge", {})
    st.caption(f"Knowledge access: up to **{k.get('clearance', '-')}** · departments: "
               f"{'all' if k.get('departments') == 'all' else ', '.join(k.get('departments', []))} · types: "
               f"{'all' if k.get('doc_types') == 'all' else ', '.join(k.get('doc_types', []))}")
    st.caption(f"Tools: {', '.join(me['tools'])}")
    st.caption(f"Session: `{ss.session_id}`")
    c1, c2 = st.columns(2)
    if c1.button("New chat"):
        ss.session_id, ss.chat, ss.activity, ss.pending = uuid.uuid4().hex[:12], [], [], None
        ss.chat_cookie_pending = ss.session_id
        st.rerun()
    if c2.button("Sign out"):
        api("POST", "/auth/logout")
        forget_session("You have signed out.")
        st.rerun()

    st.subheader("💬 Conversations")
    convs = api("GET", "/chat/sessions").json().get("conversations", [])
    if not convs:
        st.caption("Your conversations will appear here.")
    for cv in convs[:15]:
        label = (cv["title"] or "Untitled")[:42] + ("…" if len(cv["title"]) > 42 else "")
        when = time.strftime("%d %b %H:%M", time.localtime(cv["last"]))
        current = cv["session_id"] == ss.session_id
        if st.button(f"{'▶ ' if current else ''}{label}", key=f"conv_{cv['session_id']}", help=f"{when} · "
                     f"{cv['turns']} question(s)", use_container_width=True, disabled=current):
            open_conversation(cv["session_id"])
            st.rerun()
    if any(cv["session_id"] == ss.session_id for cv in convs) and st.button("🗑️ Delete this conversation"):
        api("DELETE", f"/chat/sessions/{ss.session_id}")
        ss.session_id, ss.chat, ss.activity, ss.pending = uuid.uuid4().hex[:12], [], [], None
        ss.chat_cookie_pending = ss.session_id
        st.rerun()

    mode = "Chat"
    if me["role"] == "admin":
        st.divider()
        mode = st.radio("View", ["Chat", "Admin console"], horizontal=True, key="mode")
        st.subheader("Resilience demo (chaos)")
        st.caption("Each switch simulates an outage so you can show graceful degradation. Keep them OFF for normal use.")
        health = api("GET", "/health").json()
        active = set(health["active_faults"])
        if active:
            st.warning("Simulated outage ON: " + ", ".join(sorted(active)))
        for fault, label in (("vector_db", "Pinecone outage"), ("llm", "LLM outage"), ("mcp", "MCP outage"),
                             ("tool_timeout", "Tool timeouts")):
            on = st.toggle(label, value=fault in active, key=f"chaos_{fault}")
            if on != (fault in active):
                api("POST", "/admin/chaos", json={"fault": fault, "enabled": on})
                st.rerun()
    st.divider()
    h = api("GET", "/health").json()
    st.caption(f"LLM: {h['llm_provider']} · Vector DB: {h['vector_backend']} · Tracing: "
               f"{'LangSmith ✅' if h['tracing'] else 'off'}")
    st.caption("Modules: " + ", ".join(f"{k} {v}" for k, v in h["modules"].items()))


# ---------------------------------------------------------------- first sign-in: new password
if (ss.user or {}).get("must_change_password"):
    st.header("Set a new password")
    st.info("Your account uses a temporary password. Choose a new one (at least 12 characters, letters with digits "
            "or symbols) to continue.")
    with st.form("change_pw"):
        cur = st.text_input("Temporary password", type="password")
        new = st.text_input("New password", type="password")
        again = st.text_input("Repeat new password", type="password")
        if st.form_submit_button("Change password"):
            if new != again:
                st.error("The new passwords do not match")
            else:
                r = api("POST", "/auth/change-password", json={"current_password": cur, "new_password": new})
                if r.status_code == 200:
                    forget_session("Password changed. Please sign in with the new password.")  # all sessions end
                    st.rerun()
                st.error(r.json().get("message", "Could not change the password"))
    st.stop()

# ---------------------------------------------------------------- admin console
if mode == "Admin console":
    import admin_console

    admin_console.render(api, me)
    st.stop()

# ---------------------------------------------------------------- layout
chat_col, panel_col = st.columns([3, 2], gap="large")


def render_event(e: dict) -> None:
    icon = ICONS.get(e["type"], "•")
    st.markdown(f"{icon} **{e['type']}** · {e['message']}")
    if e["type"] == "plan" and e.get("code"):
        with st.expander("Generated Python search plan"):
            st.code(e["code"], language="python")
    if e["type"] == "retrieval" and e.get("results"):
        with st.expander("Hybrid scores (dense · sparse · rerank)"):
            st.dataframe(e["results"], hide_index=True, use_container_width=True)
    if e["type"] == "tool" and e.get("status") not in (None, "requested"):
        st.caption(f"↳ status: {e['status']} · {e.get('duration_ms', 0)} ms" + (f" · {e['error']}" if e.get("error") else ""))
    if e["type"] == "validation" and e.get("issues"):
        st.caption("↳ " + "; ".join(e["issues"]))
    if e["type"] == "security" and e.get("categories"):
        st.caption(f"↳ risk {e.get('score')} · {', '.join(e['categories'])}")


def render_panel(container, events: list[dict], running: bool) -> None:
    with container.container():
        nodes = [e for e in events if e["type"] == "node" and e.get("status") == "started"]
        current = nodes[-1]["node"] if nodes else "-"
        st.markdown(f"#### 🤖 Agent activity {'⏳' if running else ''}")
        st.markdown(f"**Active node:** `{current if running else 'done'}`")
        with st.container(height=760, border=False):
            for e in events[-80:]:
                if e["type"] == "node" and e.get("status") == "started":
                    continue
                render_event(e)


def stream(path: str, payload: dict, answer_box, panel_box) -> dict:
    events, answer, final = [], "", {}
    ss.pending = None
    answer_box.caption("⏳ Starting…")
    with httpx.stream("POST", f"{API}{path}", json=payload, timeout=httpx.Timeout(900, connect=10),
                      headers={"Authorization": f"Bearer {ss.token}"}) as r:
        if r.status_code != 200:
            body = json.loads(r.read() or b"{}")
            answer_box.error(body.get("message", f"Request failed ({r.status_code})"))
            return {"answer": body.get("message", "Request failed"), "error": True}
        event = None
        for line in r.iter_lines():
            if line.startswith("event:"):
                event = line[6:].strip()
            elif line.startswith("data:"):
                data = json.loads(line[5:].strip() or "{}")
                if event == "token":
                    answer = "" if data.get("reset") else answer + data.get("text", "")
                    answer_box.markdown(answer + "▌")
                elif event == "activity":
                    events.append(data)
                    render_panel(panel_box, events, True)
                    if not answer and data.get("message"):  # say what is happening until the answer starts
                        answer_box.caption("⏳ " + str(data["message"]).lstrip("▶■ ")[:160])
                elif event == "approval_required":
                    ss.pending = data
                elif event == "final":
                    final = data
                elif event == "error":
                    final = {"answer": data["message"], "error": True}
    final.setdefault("answer", answer)
    answer_box.markdown(final["answer"])
    ss.activity = events
    render_panel(panel_box, events, False)
    return final


def show_meta(meta: dict) -> None:
    if meta.get("citations"):
        with st.expander(f"📚 Sources ({len(meta['citations'])})"):
            for c in meta["citations"]:
                st.caption(f"`{c['id']}` · {c['title']} — {c['section']} ({c['access_level']})")
    if meta.get("degraded"):
        st.warning("Degraded mode: " + ", ".join(meta["degraded"]))
    v = meta.get("validation") or {}
    if v.get("issues"):
        st.caption("🛡️ Validator: " + "; ".join(v["issues"]))


with chat_col:
    st.subheader("Chat")
    for i, m in enumerate(ss.chat):
        with st.chat_message(m["role"]):
            st.markdown(m["content"])
            if m["role"] == "assistant" and m.get("meta"):
                show_meta(m["meta"])
                if m.get("run_id"):
                    f1, f2, _ = st.columns([1, 1, 8])
                    for col, score, icon in ((f1, 1, "👍"), (f2, -1, "👎")):
                        if col.button(icon, key=f"fb{i}{score}"):
                            api("POST", "/feedback", json={"run_id": m["run_id"], "session_id": ss.session_id,
                                                          "score": score})
                            st.toast("Thanks - feedback recorded (and sent to LangSmith if enabled)")

panel_box = panel_col.empty()
render_panel(panel_box, ss.activity, False)

with chat_col:
    if ss.pending:
        st.warning(f"✋ Approval required: **{ss.pending['tool']}** with {ss.pending['args']}")
        if ss.user["role"] == "admin":
            a1, a2 = st.columns(2)
            decision = True if a1.button("Approve") else (False if a2.button("Reject") else None)
            if decision is not None:
                with st.chat_message("assistant"):
                    box = st.empty()
                    final = stream("/chat/resume", {"session_id": ss.session_id, "approved": decision}, box, panel_box)
                ss.chat.append({"role": "assistant", "content": final["answer"], "run_id": final.get("run_id"),
                                "meta": final})
                st.rerun()

    prompt = st.chat_input("Ask about policies, incidents, runbooks, architecture…")
    if prompt:
        if not ss.chat:
            ss.chat_cookie_pending = ss.session_id  # a refresh reopens this conversation
        ss.chat.append({"role": "user", "content": prompt})
        with st.chat_message("user"):
            st.markdown(prompt)
        with st.chat_message("assistant"):
            box = st.empty()
            final = stream("/chat/stream", {"message": prompt, "session_id": ss.session_id}, box, panel_box)
        if not ss.pending:
            ss.chat.append({"role": "assistant", "content": final["answer"], "run_id": final.get("run_id"),
                            "meta": final})
        st.rerun()
