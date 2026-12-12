"""Account management, per-account history and audit filtering through the API."""
from fastapi.testclient import TestClient

from app.main import app


def _login(c, user, pw):
    r = c.post("/auth/login", json={"username": user, "password": pw})
    return r, ({"Authorization": f"Bearer {r.json()['access_token']}"} if r.status_code == 200 else {})


def test_account_lifecycle_and_history():
    with TestClient(app) as c:
        _, admin = _login(c, "admin", "admin123")
        _, analyst = _login(c, "analyst", "analyst123")
        assert c.get("/admin/accounts", headers=analyst).status_code == 403          # admins only

        r = c.post("/admin/accounts", headers=admin,
                   json={"username": "nadeesha.p", "name": "Nadeesha Perera", "role": "viewer", "department": "cards"})
        assert r.status_code == 200
        temp = r.json()["temporary_password"]
        assert len(temp) >= 12

        r, user = _login(c, "nadeesha.p", temp)
        assert r.json()["user"]["must_change_password"] is True
        assert c.post("/auth/change-password", headers=user,
                      json={"current_password": temp, "new_password": "short"}).status_code == 422
        assert c.post("/auth/change-password", headers=user,
                      json={"current_password": temp, "new_password": "Cards-team-2026!"}).status_code == 200
        assert c.get("/auth/me", headers=user).status_code == 401                    # signed out everywhere
        r, user = _login(c, "nadeesha.p", "Cards-team-2026!")
        assert r.json()["user"]["must_change_password"] is False

        # promote: existing sessions end so the new role applies at once
        r = c.patch("/admin/accounts/nadeesha.p", headers=admin, json={"role": "analyst"})
        assert r.json()["changes"] == ["role: viewer -> analyst"] and r.json()["sessions_ended"] == 1
        assert c.get("/auth/me", headers=user).status_code == 401

        # disable: cannot sign in, same message as a wrong password (no enumeration)
        c.patch("/admin/accounts/nadeesha.p", headers=admin, json={"disabled": True})
        r, _ = _login(c, "nadeesha.p", "Cards-team-2026!")
        assert r.status_code == 401 and "invalid username or password" in r.json()["message"]

        h = c.get("/admin/accounts/nadeesha.p/history", headers=admin).json()
        actions = {(e["action"], e["outcome"]) for e in h["events"]}
        assert {("account_created", "success"), ("password_change", "success"), ("account_updated", "success"),
                ("login", "success"), ("login", "failed")} <= actions
        assert h["stats"]["logins_failed"] >= 1

        log = c.get("/admin/audit", headers=admin, params={"actor": "nadeesha.p", "action": "login"}).json()
        assert log["integrity"]["valid"] and all(e["actor"] == "nadeesha.p" for e in log["events"])


def test_admin_guard_rails():
    with TestClient(app) as c:
        _, admin = _login(c, "admin", "admin123")
        r = c.patch("/admin/accounts/admin", headers=admin, json={"role": "viewer"})
        assert r.status_code == 403                                                   # not your own role
        r = c.patch("/admin/accounts/admin", headers=admin, json={"disabled": True})
        assert r.status_code == 403                                                   # not yourself
        r = c.post("/admin/accounts", headers=admin,
                   json={"username": "Bad Name!", "name": "X Y", "role": "viewer", "department": "ops"})
        assert r.status_code == 422
        r = c.post("/admin/accounts", headers=admin,
                   json={"username": "dup.user", "name": "Dup", "role": "admin", "department": "ops"})
        assert c.post("/admin/accounts", headers=admin,
                      json={"username": "dup.user", "name": "Dup", "role": "viewer", "department": "ops"}).status_code == 400
        denied = c.get("/admin/audit", headers=admin, params={"action": "account_updated", "outcome": "denied"}).json()
        assert len(denied["events"]) >= 2


def test_last_admin_cannot_be_removed():
    from app.core.errors import AuthorizationError
    from app.security.accounts import get_accounts
    from app.security.rbac import Role
    import pytest

    store = get_accounts()
    for a in store.list():  # leave exactly one active admin
        if a.role == Role.ADMIN and a.username != "admin":
            store.update(a.username, "admin", disabled=True)
    store.create("helper.admin", "Helper", Role.ADMIN, "it", "admin")
    store.update("helper.admin", "admin", disabled=True)
    with pytest.raises(AuthorizationError, match="last active administrator"):
        store.update("admin", "helper.admin", role=Role.VIEWER)


def test_temporary_password_blocks_api_until_changed():
    from fastapi.testclient import TestClient

    from app.main import app
    from app.security.accounts import get_accounts

    with TestClient(app) as c:
        ha = {"Authorization": "Bearer " + c.post("/auth/login", json={"username": "admin", "password": "admin123"}).json()["access_token"]}
        c.post("/admin/accounts", json={"username": "temp_user", "name": "Temp User", "role": "viewer",
                                        "department": "retail"}, headers=ha)
        temp = c.post("/admin/accounts/temp_user/reset-password", headers=ha).json()["temporary_password"]
        h = {"Authorization": "Bearer " + c.post("/auth/login", json={"username": "temp_user", "password": temp}).json()["access_token"]}
        assert c.get("/auth/me", headers=h).json()["must_change_password"] is True
        assert c.post("/chat/stream", json={"message": "hi", "session_id": "s1"}, headers=h).status_code == 403
        assert get_accounts().get("temp_user").must_change_password


def test_audit_filters_are_fixed_sql_and_wildcard_safe(tmp_path):
    import asyncio

    from app.security.audit import AuditLog

    log = AuditLog(tmp_path / "a.db")
    asyncio.run(log.record("admin", "admin", "account_updated", "success", target="a_b"))
    asyncio.run(log.record("admin", "admin", "account_updated", "success", target="aXb"))
    asyncio.run(log.record("viewer", "viewer", "login", "failed"))
    assert len(log.query()) == 3
    assert [e["actor"] for e in log.query(outcome="failed")] == ["viewer"]
    assert len(log.query(target="a_b")) == 1          # "_" is a literal, not a wildcard
    assert len(log.query(action="%")) == 0            # "%" is a literal too
    assert len(log.query(involving="viewer")) == 1
    assert log.verify()["valid"]
