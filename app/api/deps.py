"""FastAPI dependencies: authentication and role checks."""
from __future__ import annotations

import structlog
from fastapi import Depends, Request

from app.core.errors import AuthenticationError, AuthorizationError
from app.security.auth import Principal, verify_token
from app.security.sessions import fingerprint
from app.security.rbac import Role


async def current_principal(request: Request) -> Principal:
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise AuthenticationError("missing bearer token")
    principal = verify_token(token, fingerprint(request.headers.get("user-agent")))
    structlog.contextvars.bind_contextvars(user_id=principal.user_id, role=principal.role.value)
    # a temporary password must be changed before anything else works (enforced here, not only in the UI)
    if request.url.path not in PASSWORD_CHANGE_ALLOWED:
        from app.security.accounts import get_accounts

        acc = get_accounts().get(principal.user_id)
        if acc is not None and acc.must_change_password:
            raise AuthorizationError("password change required before using the assistant")
    return principal


PASSWORD_CHANGE_ALLOWED = {"/auth/me", "/auth/change-password", "/auth/logout"}


def require_role(*roles: Role):
    async def checker(p: Principal = Depends(current_principal)) -> Principal:
        if p.role not in roles:
            raise AuthorizationError(f"requires role: {', '.join(r.value for r in roles)}")
        return p
    return checker
