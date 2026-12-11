from fastapi.testclient import TestClient

from app.main import app


def _token(client, user):
    return client.post("/auth/login", json={"username": user, "password": f"{user}123"}).json()["access_token"]


def test_api_security_surface():
    with TestClient(app) as c:
        assert c.post("/chat/stream", json={"message": "hi", "session_id": "s"}).status_code == 401
        t = _token(c, "analyst")
        h = {"Authorization": f"Bearer {t}"}
        assert c.get("/admin/audit", headers=h).status_code == 403
        assert c.post("/chat/stream", json={"message": "hi", "session_id": "../etc"}, headers=h).status_code == 422
        assert c.post("/chat/stream", json={"message": "hi", "session_id": "s", "role": "admin"},
                      headers=h).status_code == 422  # unknown fields rejected
        r = c.get("/health")
        assert r.headers["x-frame-options"] == "DENY" and r.json()["modules"]["security"]


def test_chat_stream_sse():
    with TestClient(app) as c:
        h = {"Authorization": f"Bearer {_token(c, 'viewer')}"}
        body = c.post("/chat/stream", json={"message": "What does the certificate rotation runbook say?",
                                             "session_id": "t1"}, headers=h).text
        assert "event: activity" in body and "event: token" in body and "event: final" in body
