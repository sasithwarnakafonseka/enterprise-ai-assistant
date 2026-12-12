"""Server-side sessions: all authentication state lives on the server.

The client only ever holds an opaque, random 256-bit session id. It carries no
user id, role or expiry, so there is nothing to read, forge or replay after
logout:

* the server stores only sha256(session id), so a leaked session table cannot be
  turned back into working tokens
* the role is looked up from the user store on every request, so a role change
  or a disabled account takes effect immediately
* idle timeout (30 min) and absolute lifetime (8 h), both enforced server-side
* logout deletes the session; an admin can revoke every session of a user at once
* optional binding to the client's user-agent, so a stolen id is less useful elsewhere

Store is pluggable: `RedisSessionStore` when REDIS_URL is set (shared by every
API replica, survives restarts, TTL-expired keys), otherwise
`InMemorySessionStore` for a single local process. If the store is unreachable,
authentication fails closed.
"""
from __future__ import annotations

import hashlib
import secrets
import threading
import time
from dataclasses import dataclass
from typing import Protocol


@dataclass
class Session:
    user_id: str
    created: float
    last_seen: float
    client_fingerprint: str


class SessionStore(Protocol):
    def put(self, key: str, session: Session) -> None: ...
    def get(self, key: str) -> Session | None: ...
    def delete(self, key: str) -> None: ...
    def delete_user(self, user_id: str) -> int: ...
    def count_user(self, user_id: str) -> int: ...
    def oldest_user(self, user_id: str) -> str | None: ...


class InMemorySessionStore:
    def __init__(self):
        self._data: dict[str, Session] = {}
        self._lock = threading.Lock()

    def put(self, key, session):
        with self._lock:
            self._data[key] = session

    def get(self, key):
        with self._lock:
            return self._data.get(key)

    def delete(self, key):
        with self._lock:
            self._data.pop(key, None)

    def delete_user(self, user_id):
        with self._lock:
            keys = [k for k, s in self._data.items() if s.user_id == user_id]
            for k in keys:
                del self._data[k]
            return len(keys)

    def count_user(self, user_id):
        with self._lock:
            return sum(1 for s in self._data.values() if s.user_id == user_id)

    def oldest_user(self, user_id):
        with self._lock:
            mine = [(s.created, k) for k, s in self._data.items() if s.user_id == user_id]
            return min(mine)[1] if mine else None


class RedisSessionStore:
    """Shared across API replicas and restarts. Keys expire by themselves (Redis TTL
    = idle timeout, refreshed on use), so abandoned sessions never pile up.

    sess:<sha256(id)>    hash {user_id, created, last_seen, fp}
    user_sess:<user_id>  set of that user's session keys (for revoke-all)
    """

    def __init__(self, url: str, ttl_seconds: int):
        import redis

        self.r = redis.Redis.from_url(url, decode_responses=True, socket_timeout=2, socket_connect_timeout=2)
        self.ttl = ttl_seconds

    def put(self, key, session):
        pipe = self.r.pipeline()
        pipe.hset(f"sess:{key}", mapping={"user_id": session.user_id, "created": session.created,
                                          "last_seen": session.last_seen, "fp": session.client_fingerprint})
        pipe.expire(f"sess:{key}", self.ttl)
        pipe.sadd(f"user_sess:{session.user_id}", key)
        pipe.expire(f"user_sess:{session.user_id}", 9 * 3600)
        pipe.execute()

    def get(self, key):
        d = self.r.hgetall(f"sess:{key}")
        if not d:
            return None
        return Session(d["user_id"], float(d["created"]), float(d["last_seen"]), d.get("fp", ""))

    def delete(self, key):
        d = self.r.hget(f"sess:{key}", "user_id")
        pipe = self.r.pipeline()
        pipe.delete(f"sess:{key}")
        if d:
            pipe.srem(f"user_sess:{d}", key)
        pipe.execute()

    def delete_user(self, user_id):
        keys = self.r.smembers(f"user_sess:{user_id}")
        live = [k for k in keys if self.r.exists(f"sess:{k}")]
        pipe = self.r.pipeline()
        for k in keys:
            pipe.delete(f"sess:{k}")
        pipe.delete(f"user_sess:{user_id}")
        pipe.execute()
        return len(live)

    def count_user(self, user_id):
        keys = self.r.smembers(f"user_sess:{user_id}")
        stale = [k for k in keys if not self.r.exists(f"sess:{k}")]
        if stale:
            self.r.srem(f"user_sess:{user_id}", *stale)
        return len(keys) - len(stale)

    def oldest_user(self, user_id):
        mine = []
        for k in self.r.smembers(f"user_sess:{user_id}"):
            created = self.r.hget(f"sess:{k}", "created")
            if created is not None:
                mine.append((float(created), k))
        return min(mine)[1] if mine else None

    def ping(self) -> bool:
        return bool(self.r.ping())


def _key(session_id: str) -> str:
    return hashlib.sha256(session_id.encode()).hexdigest()


def fingerprint(user_agent: str | None) -> str:
    return hashlib.sha256((user_agent or "").encode()).hexdigest()[:16]


class SessionManager:
    IDLE_SECONDS = 30 * 60
    ABSOLUTE_SECONDS = 8 * 60 * 60
    MAX_PER_USER = 5

    def __init__(self, store: SessionStore | None = None):
        self.store = store or InMemorySessionStore()

    def create(self, user_id: str, client_fp: str = "") -> str:
        while self.store.count_user(user_id) >= self.MAX_PER_USER:  # cap concurrent sessions: drop the OLDEST only
            oldest = self.store.oldest_user(user_id)
            if oldest is None:
                break
            self.store.delete(oldest)
        session_id = secrets.token_urlsafe(32)
        now = time.time()
        self.store.put(_key(session_id), Session(user_id, now, now, client_fp))
        return session_id

    def resolve(self, session_id: str, client_fp: str = "") -> str | None:
        key = _key(session_id)
        try:
            s = self.store.get(key)
        except Exception:  # session store unreachable: fail CLOSED (no session = no access)
            return None
        if s is None:
            return None
        now = time.time()
        if now - s.last_seen > self.IDLE_SECONDS or now - s.created > self.ABSOLUTE_SECONDS:
            self.store.delete(key)
            return None
        if s.client_fingerprint and client_fp and s.client_fingerprint != client_fp:
            return None
        s.last_seen = now  # sliding idle window
        self.store.put(key, s)
        return s.user_id

    def destroy(self, session_id: str) -> None:
        self.store.delete(_key(session_id))

    def destroy_user(self, user_id: str) -> int:
        return self.store.delete_user(user_id)

    def active_count(self, user_id: str) -> int:
        try:
            return self.store.count_user(user_id)
        except Exception:
            return 0


def build_store() -> SessionStore:
    from app.core.config import get_settings

    url = get_settings().redis_url
    return RedisSessionStore(url, SessionManager.IDLE_SECONDS) if url else InMemorySessionStore()


sessions = SessionManager(build_store())
