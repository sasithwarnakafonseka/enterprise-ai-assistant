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


def test_chat_history_is_per_user_and_private():
    import json as _json

    with TestClient(app) as c:
        hv = {"Authorization": f"Bearer {_token(c, 'viewer')}"}
        ha = {"Authorization": f"Bearer {_token(c, 'analyst')}"}
        c.post("/chat/stream", json={"message": "What is the minimum password length?", "session_id": "hist1"},
               headers=hv).text
        convs = c.get("/chat/sessions", headers=hv).json()["conversations"]
        assert any(cv["session_id"] == "hist1" and "password" in cv["title"] for cv in convs)
        msgs = c.get("/chat/sessions/hist1", headers=hv).json()["messages"]
        assert msgs and "14" in msgs[-1]["answer"]                      # full answer kept, not a preview
        assert c.get("/chat/sessions/hist1", headers=ha).json()["messages"] == []   # another user sees nothing
        assert all(cv["session_id"] != "hist1" for cv in c.get("/chat/sessions", headers=ha).json()["conversations"])
        assert c.get("/chat/sessions/..%2Fetc", headers=hv).status_code in (404, 422)
        assert c.delete("/chat/sessions/hist1", headers=hv).json()["deleted_turns"] >= 1
        assert c.get("/chat/sessions/hist1", headers=hv).json()["messages"] == []


def test_old_personal_data_is_scrubbed_on_start(tmp_path):
    import sqlite3

    from app.memory.store import LongTermMemory

    db = tmp_path / "m.db"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE interactions (user_id TEXT, session_id TEXT, question TEXT, intent TEXT, "
              "answer_preview TEXT, ts REAL)")
    c.execute("INSERT INTO interactions VALUES ('u','s','my card is 4111 1111 1111 1111','qa','ok',1)")
    c.commit()
    c.close()
    LongTermMemory(db)
    assert "4111" not in sqlite3.connect(db).execute("SELECT question FROM interactions").fetchone()[0]
