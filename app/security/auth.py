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

Swap point: replace the account store + `authenticate()` with Keycloak/OIDC token
verification; the rest of the system only consumes `Principal`.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import time
import uuid
from dataclasses import dataclass, field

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
    scope: dict = field(default_factory=dict)  # knowledge access scope, read from the account store

    def as_dict(self) -> dict:
        return {"user_id": self.user_id, "name": self.name, "role": self.role.value, "department": self.department,
                "scope": self.scope}


# Accounts live in the persistent account store (accounts.py), seeded with the
# demo users on first start and managed by administrators at runtime.
_DUMMY_HASH = hash_password(secrets.token_urlsafe(16))  # uniform timing for unknown users


def _account(username: str):
    from app.security.accounts import get_accounts

    return get_accounts().get(username)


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
    acc = _account(username)
    # always run a hash check to keep timing uniform for unknown users
    ok = verify_password(password, acc.password_hash if acc else _DUMMY_HASH) and acc is not None
    if not ok or acc.disabled:  # same message for a disabled account: no account enumeration
        _failures.setdefault(username, []).append(time.time())
        raise AuthenticationError("invalid username or password")
    _failures.pop(username, None)
    return Principal(username, acc.name, acc.role, acc.department, acc.scope.as_dict())


def _principal(user_id: str) -> Principal | None:
    acc = _account(user_id)
    if acc is None or acc.disabled:
        return None
    return Principal(user_id, acc.name, acc.role, acc.department, acc.scope.as_dict())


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
        p = _principal(user_id) if user_id else None  # role and status read fresh on every request
        if p is None:
            raise AuthenticationError("session expired or invalid")
        return p
    try:
        claims = jwt.decode(token, s.jwt_secret, algorithms=["HS256"], audience=AUDIENCE, issuer=ISSUER,
                            options={"require": ["exp", "iat", "sub", "role", "jti"]})
    except jwt.PyJWTError as exc:
        raise AuthenticationError(f"invalid token: {exc}") from exc
    if claims["jti"] in _revoked:
        raise AuthenticationError("token revoked")
    p = _principal(claims["sub"])
    if p is None or p.role.value != claims["role"]:
        raise AuthenticationError("token subject no longer valid")
    return p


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
