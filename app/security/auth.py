"""Authentication (Option A: hard-coded users) with production-grade mechanics.

* passwords stored only as PBKDF2-SHA256 hashes (210k iterations, per-user salt)
* constant-time comparison, generic error message (no user enumeration)
* brute-force lockout: 5 failures -> 5 minute lock per username
* AUTH_MODE=session (default): server-side sessions - the client holds only an
  opaque random id; user, role and expiry live on the server (sessions.py)
* AUTH_MODE=jwt: short-lived HS256 JWT with iss/aud/exp/iat/jti claims + jti
  deny-list (useful when a separate identity provider issues tokens)
* in both modes the role comes ONLY from the server's user store / verified
  token, never from the request body or the conversation

Swap point: replace `USERS` + `authenticate()` with Keycloak/OIDC token
verification; the rest of the system only consumes `Principal`.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import time
import uuid
from dataclasses import dataclass

import jwt

from app.core.config import get_settings
from app.core.errors import AuthenticationError
from app.security.rbac import Role
from app.security.sessions import sessions

ISSUER, AUDIENCE = "enterprise-ai-assistant", "assistant-api"
ITERATIONS = 210_000


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or os.urandom(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, ITERATIONS)
    return f"pbkdf2_sha256${ITERATIONS}${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    _, iters, salt, digest = stored.split("$")
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(iters))
    return hmac.compare_digest(dk.hex(), digest)


@dataclass(frozen=True)
class Principal:
    user_id: str
    name: str
    role: Role
    department: str

    def as_dict(self) -> dict:
        return {"user_id": self.user_id, "name": self.name, "role": self.role.value, "department": self.department}


# Demo accounts (Option A). Hashes are computed at start-up from env-overridable
# passwords so no plaintext password lives in the repository history in prod.
_s = get_settings()
_DEMO = [  # development defaults; production refuses to start unless real passwords are set
    ("viewer", "Nimal Perera", Role.VIEWER, "retail", _s.demo_viewer_password or "viewer123"),
    ("analyst", "Ayesha Fernando", Role.ANALYST, "payments", _s.demo_analyst_password or "analyst123"),
    ("admin", "Kasun Silva", Role.ADMIN, "technology", _s.demo_admin_password or "admin123"),
]
USERS = {u: {"name": n, "role": r, "department": d, "password_hash": hash_password(p)} for u, n, r, d, p in _DEMO}

_failures: dict[str, list[float]] = {}
_revoked: set[str] = set()
MAX_FAILURES, LOCK_SECONDS = 5, 300


def _locked(username: str) -> bool:
    now = time.time()
    recent = [t for t in _failures.get(username, []) if now - t < LOCK_SECONDS]
    _failures[username] = recent
    return len(recent) >= MAX_FAILURES


def authenticate(username: str, password: str) -> Principal:
    if _locked(username):
        raise AuthenticationError("account temporarily locked after repeated failures")
    user = USERS.get(username)
    # always run a hash check to keep timing uniform for unknown users
    ok = verify_password(password, user["password_hash"] if user else USERS["viewer"]["password_hash"]) and user
    if not ok:
        _failures.setdefault(username, []).append(time.time())
        raise AuthenticationError("invalid username or password")
    _failures.pop(username, None)
    return Principal(username, user["name"], user["role"], user["department"])


def _principal(user_id: str) -> Principal:
    user = USERS[user_id]
    return Principal(user_id, user["name"], user["role"], user["department"])


def issue_token(p: Principal, client_fp: str = "") -> str:
    s = get_settings()
    if s.auth_mode == "session":
        return sessions.create(p.user_id, client_fp)
    now = int(time.time())
    claims = {"sub": p.user_id, "name": p.name, "role": p.role.value, "dept": p.department,
              "iss": ISSUER, "aud": AUDIENCE, "iat": now, "exp": now + s.jwt_ttl_minutes * 60,
              "jti": uuid.uuid4().hex}
    return jwt.encode(claims, s.jwt_secret, algorithm="HS256")


def verify_token(token: str, client_fp: str = "") -> Principal:
    s = get_settings()
    if s.auth_mode == "session":
        if len(token) > 128:
            raise AuthenticationError("invalid session")
        user_id = sessions.resolve(token, client_fp)
        if user_id is None or user_id not in USERS:
            raise AuthenticationError("session expired or invalid")
        return _principal(user_id)  # role read fresh from the user store every request
    try:
        claims = jwt.decode(token, s.jwt_secret, algorithms=["HS256"], audience=AUDIENCE, issuer=ISSUER,
                            options={"require": ["exp", "iat", "sub", "role", "jti"]})
    except jwt.PyJWTError as exc:
        raise AuthenticationError(f"invalid token: {exc}") from exc
    if claims["jti"] in _revoked:
        raise AuthenticationError("token revoked")
    if claims["sub"] not in USERS or USERS[claims["sub"]]["role"].value != claims["role"]:
        raise AuthenticationError("token subject no longer valid")
    return Principal(claims["sub"], claims["name"], Role(claims["role"]), claims["dept"])


def revoke(token: str) -> None:
    s = get_settings()
    if s.auth_mode == "session":
        sessions.destroy(token)
        return
    claims = jwt.decode(token, s.jwt_secret, algorithms=["HS256"], audience=AUDIENCE, issuer=ISSUER)
    _revoked.add(claims["jti"])


def revoke_user(user_id: str) -> int:
    """Admin action: end every active session of a user immediately."""
    return sessions.destroy_user(user_id)
