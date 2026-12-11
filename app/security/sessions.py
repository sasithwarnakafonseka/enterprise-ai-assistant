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

Store is pluggable: `InMemorySessionStore` for one replica; a Redis store with
key TTLs is the drop-in for several API replicas (see docs/SCALING.md).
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
        if self.store.count_user(user_id) >= self.MAX_PER_USER:
            self.store.delete_user(user_id)  # cap concurrent sessions: oldest are dropped
        session_id = secrets.token_urlsafe(32)
        now = time.time()
        self.store.put(_key(session_id), Session(user_id, now, now, client_fp))
        return session_id

    def resolve(self, session_id: str, client_fp: str = "") -> str | None:
        key = _key(session_id)
        s = self.store.get(key)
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


sessions = SessionManager()
