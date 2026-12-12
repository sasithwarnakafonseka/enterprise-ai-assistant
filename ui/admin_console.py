"""Administrator console: accounts, activity log, and per-account history.

Everything here calls admin-only API endpoints; the API enforces the role and
audits every action, so this page holds no authority of its own.
"""
from __future__ import annotations

import json
from datetime import datetime

import streamlit as st

ROLES = ["viewer", "analyst", "admin"]
OUTCOME_ICON = {"success": "✅", "failed": "❌", "denied": "⛔", "blocked": "🛡️", "rejected": "⛔",
                "approval_requested": "✋", "approved": "👍", "timeout": "⏱️", "started": "▶️", "changed": "🔧"}


def _ts(t) -> str:
    return datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M:%S") if t else "-"


def _detail(raw: str) -> str:
    try:
        d = json.loads(raw)
    except Exception:
        return raw[:120]
    return ", ".join(f"{k}={v}" for k, v in d.items() if v not in (None, "", [], {}))[:160]


def _events_table(events: list[dict]) -> list[dict]:
    return [{"When": _ts(e["ts"]), "User": e["actor"], "Role": e["role"],
             "Action": e["action"], "Result": f"{OUTCOME_ICON.get(e['outcome'], '•')} {e['outcome']}",
             "Details": _detail(e["detail"]), "#": e["seq"]} for e in events]


def _show_error(r) -> bool:
    if r.status_code >= 400:
        st.error(r.json().get("message", f"Request failed ({r.status_code})"))
        return True
    return False


def _scope_text(k: dict | None) -> str:
    if not k:
        return "-"
    deps = "all depts" if k["departments"] == "all" else ", ".join(k["departments"])
    types = "all types" if k["doc_types"] == "all" else ", ".join(k["doc_types"])
    return f"up to {k['clearance']} · {deps} · {types}"


def render(api, me: dict) -> None:
    st.header("Admin console")
    tab_acc, tab_log, tab_hist = st.tabs(["👥 Accounts", "📜 Activity log", "🔎 Account history"])

    # ------------------------------------------------------------ accounts
    with tab_acc:
        r = api("GET", "/admin/accounts")
        if _show_error(r):
            return
        accounts = r.json()["accounts"]
        st.dataframe([{"Username": a["username"], "Name": a["name"], "Role": a["role"], "Department": a["department"],
                       "Knowledge": _scope_text(a.get("knowledge")),
                       "Status": "🚫 disabled" if a["disabled"] else "✅ active",
                       "Must change password": "yes" if a["must_change_password"] else "",
                       "Active sessions": a["active_sessions"], "Last login": _ts(a["last_login_at"]),
                       "Last IP": a["last_login_ip"] or "-", "Created by": a["created_by"]} for a in accounts],
                     hide_index=True, use_container_width=True)

        if "new_secret" in st.session_state:
            u, pw = st.session_state.pop("new_secret")
            st.success(f"Temporary password for **{u}** (shown once, the user must change it at first sign-in):")
            st.code(pw, language=None)

        left, right = st.columns(2, gap="large")
        with left:
            st.subheader("Create account")
            with st.form("create_account", clear_on_submit=True):
                username = st.text_input("Username", placeholder="e.g. nadeesha.p")
                name = st.text_input("Full name")
                role = st.selectbox("Role", ROLES)
                dept = st.text_input("Department", placeholder="e.g. payments")
                if st.form_submit_button("Create"):
                    r = api("POST", "/admin/accounts",
                            json={"username": username.strip().lower(), "name": name, "role": role, "department": dept})
                    if not _show_error(r):
                        st.session_state["new_secret"] = (username, r.json()["temporary_password"])
                        st.rerun()

        with right:
            st.subheader("Manage account")
            names = [a["username"] for a in accounts]
            target = st.selectbox("Account", names, key="manage_target")
            acc = next(a for a in accounts if a["username"] == target)
            is_self = target == me["user_id"]
            with st.form("update_account"):
                new_name = st.text_input("Full name", value=acc["name"])
                new_role = st.selectbox("Role", ROLES, index=ROLES.index(acc["role"]), disabled=is_self)
                new_dept = st.text_input("Department", value=acc["department"])
                new_disabled = st.toggle("Disabled", value=acc["disabled"], disabled=is_self)
                if is_self:
                    st.caption("You cannot change your own role or disable your own account.")
                if st.form_submit_button("Save changes"):
                    payload = {"name": new_name, "department": new_dept}
                    if not is_self:
                        payload.update(role=new_role, disabled=new_disabled)
                    r = api("PATCH", f"/admin/accounts/{target}", json=payload)
                    if not _show_error(r):
                        d = r.json()
                        st.success(("Saved: " + "; ".join(d["changes"])) if d["changes"] else "No changes")
                        if d["sessions_ended"]:
                            st.info(f"{d['sessions_ended']} active session(s) ended immediately.")
            st.markdown("##### 📚 Knowledge access")
            st.caption("What this person's Knowledge Assistant may search and cite. Enforced inside the search "
                       "and re-checked on every citation. Public documents stay visible to everyone.")
            opts = api("GET", "/admin/knowledge-options").json()
            k = acc.get("knowledge") or {}
            role_max = opts["role_max"][acc["role"]]
            levels = ["max"] + opts["levels"][: opts["levels"].index(role_max) + 1]
            current = k.get("clearance", role_max)
            with st.form("knowledge_access"):
                lvl = st.selectbox(f"Highest classification (role maximum: {role_max})", levels,
                                   index=levels.index(current) if current in levels and current != role_max else 0,
                                   format_func=lambda v: f"Role maximum ({role_max})" if v == "max" else v)
                deps = st.multiselect("Departments (empty = all)", opts["departments"],
                                      default=[] if k.get("departments", "all") == "all" else k["departments"])
                types = st.multiselect("Document types (empty = all)", opts["doc_types"],
                                       default=[] if k.get("doc_types", "all") == "all" else k["doc_types"])
                if st.form_submit_button("Save knowledge access"):
                    r = api("PATCH", f"/admin/accounts/{target}",
                            json={"clearance": lvl, "departments": deps, "doc_types": types})
                    if not _show_error(r):
                        d = r.json()
                        st.success(("Saved: " + "; ".join(d["changes"])) if d["changes"] else "No changes")
                        st.caption("Applies from this person's next question.")
            c1, c2 = st.columns(2)
            if c1.button("Reset password", key="reset_pw", disabled=is_self):
                r = api("POST", f"/admin/accounts/{target}/reset-password")
                if not _show_error(r):
                    st.session_state["new_secret"] = (target, r.json()["temporary_password"])
                    st.rerun()
            if c2.button("Sign out everywhere", key="revoke"):
                r = api("POST", f"/admin/sessions/{target}/revoke")
                if not _show_error(r):
                    st.success(f"{r.json()['sessions_ended']} session(s) ended")

    # ------------------------------------------------------------ activity log
    with tab_log:
        f1, f2, f3, f4 = st.columns([2, 2, 2, 1])
        users = ["(all)"] + [a["username"] for a in accounts]
        user = f1.selectbox("User", users)
        action = f2.selectbox("Action", ["(all)", "login", "chat_turn", "tool:", "account_", "password_",
                                         "approval", "prompt_injection", "sessions_revoked", "chaos", "memory_erased"])
        outcome = f3.selectbox("Result", ["(all)", "success", "failed", "denied", "blocked", "rejected",
                                          "approval_requested", "timeout"])
        hours = f4.selectbox("Last", [24, 168, 720, 0], format_func=lambda h: f"{h} h" if h else "all")
        params = {"limit": 300}
        if user != "(all)":
            params["actor"] = user
        if action != "(all)":
            params["action"] = action
        if outcome != "(all)":
            params["outcome"] = outcome
        if hours:
            params["since_hours"] = hours
        r = api("GET", "/admin/audit", params=params)
        if not _show_error(r):
            d = r.json()
            integ = d["integrity"]
            m1, m2, m3, m4 = st.columns(4)
            m1.metric("Audit chain", "✅ intact" if integ["valid"] else "❌ TAMPERED")
            m2.metric("Total entries", integ["entries"])
            m3.metric("Failed / denied", sum(v for k, v in d["summary"]["by_outcome"].items()
                                             if k in ("failed", "denied", "blocked", "rejected")))
            m4.metric("Shown", len(d["events"]))
            if not integ["valid"]:
                st.error(f"The audit log was modified: chain broken at entry {integ['broken_at']}.")
            st.dataframe(_events_table(d["events"]), hide_index=True, use_container_width=True, height=480)
            st.caption("Each entry is chained to the previous one with SHA-256; editing or deleting any row breaks "
                       "the chain and is detected above.")

    # ------------------------------------------------------------ account history
    with tab_hist:
        who = st.selectbox("Account", [a["username"] for a in accounts], key="hist_user")
        r = api("GET", f"/admin/accounts/{who}/history")
        if not _show_error(r):
            d = r.json()
            a, s = d["account"], d["stats"]
            st.markdown(f"**{a['name']}** · `{a['username']}` · {a['role']} · {a['department']} · "
                        f"{'🚫 disabled' if a['disabled'] else '✅ active'} · last login {_ts(a['last_login_at'])}"
                        f" from {a['last_login_ip'] or '-'}")
            k1, k2, k3, k4, k5 = st.columns(5)
            k1.metric("Successful logins", s["logins_ok"])
            k2.metric("Failed logins", s["logins_failed"])
            k3.metric("Denied / blocked", s["denied_or_blocked"])
            k4.metric("Active sessions", a["active_sessions"])
            k5.metric("Feedback 👍/👎", f"{s['feedback'].get('positive', 0)}/{s['feedback'].get('negative', 0)}")
            st.subheader("Activity")
            st.dataframe(_events_table(d["events"]), hide_index=True, use_container_width=True, height=320)
            st.subheader("Questions asked")
            st.dataframe([{"When": _ts(q["ts"]), "Intent": q["intent"], "Question": q["question"],
                           "Answer (start)": q["answer_preview"], "Session": q["session_id"]} for q in d["questions"]],
                         hide_index=True, use_container_width=True, height=280)
            st.caption("Viewing an account's history is itself recorded in the audit log.")
