"""Per-account knowledge access: clearance ceiling, departments, document types."""
import pytest

from app.core.errors import InvalidRequestError
from app.retrieval.hybrid import get_retriever
from app.security.accounts import get_accounts
from app.security.guardrails import check_output
from app.security.knowledge import build_scope, scope_for


def _user(role, **scope):
    return {"user_id": "t", "role": role, "scope": build_scope(role, **scope).as_dict()}


def test_clearance_cannot_exceed_role():
    assert build_scope("viewer", "restricted").levels == build_scope("viewer").levels
    assert build_scope("admin", "internal").levels == ("public", "internal")


def test_department_scope_filters_search():
    u = _user("analyst", departments=["hr"])
    res = pytest.importorskip("asyncio").run(get_retriever().search("payment gateway timeouts", u, rerank=False))
    for h in res.hits:
        assert h.metadata["access_level"] == "public" or h.metadata["department"] == "hr"


def test_doc_type_scope_filters_search_and_catalog():
    u = _user("admin", doc_types=["policy"])
    import asyncio

    res = asyncio.run(get_retriever().search("incident root cause", u, rerank=False))
    assert all(h.metadata["document_type"] == "policy" for h in res.hits)
    assert all(d["document_type"] == "policy" for d in get_retriever().catalog_for(u))


def test_validator_drops_citation_outside_scope():
    u = _user("admin", departments=["hr"])
    ev = {"INC-1#a": {"access_level": "internal", "department": "payments", "document_type": "incident"}}
    rep = check_output("Gateway failed [INC-1#a].", ev, u, requires_citations=False)
    assert "INC-1#a" in rep.removed_citations


def test_admin_update_is_validated_and_persisted():
    acc = get_accounts()
    with pytest.raises(InvalidRequestError):
        acc.update("viewer", "admin", clearance="confidential")  # above viewer maximum
    with pytest.raises(InvalidRequestError):
        acc.update("analyst", "admin", departments=["nope"])
    a, changes = acc.update("analyst", "admin", clearance="internal", departments=["payments"], doc_types=["runbook"])
    assert changes and a.scope.levels == ("public", "internal")
    assert scope_for({"role": "analyst", "scope": a.scope.as_dict()}).departments == ("payments",)
    acc.update("analyst", "admin", clearance="max", departments=[], doc_types=[])
    assert acc.get("analyst").clearance is None and acc.get("analyst").departments is None


def test_admin_api_sets_scope_and_me_reflects_it():
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        def tok(u):
            r = c.post("/auth/login", json={"username": u, "password": f"{u}123"})
            assert r.status_code == 200, r.text
            return r.json()["access_token"]
        ha = {"Authorization": f"Bearer {tok('admin')}"}
        assert c.get("/admin/knowledge-options", headers=ha).json()["role_max"]["viewer"] == "internal"
        r = c.patch("/admin/accounts/analyst", json={"departments": ["hr"], "doc_types": ["policy"]}, headers=ha)
        assert r.status_code == 200 and r.json()["changes"]
        assert c.patch("/admin/accounts/viewer", json={"clearance": "restricted"}, headers=ha).status_code == 400
        me = c.get("/auth/me", headers={"Authorization": f"Bearer {tok('analyst')}"}).json()
        assert me["knowledge"]["departments"] == ["hr"] and me["knowledge"]["doc_types"] == ["policy"]
        c.patch("/admin/accounts/analyst", json={"departments": [], "doc_types": []}, headers=ha)
