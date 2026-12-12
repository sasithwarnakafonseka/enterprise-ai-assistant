"""Account store: who can sign in, with which role, and whether they are active.

Persistent (SQLite) so administrators can manage accounts at runtime:
create, change role or department, disable/enable, reset password.

Rules enforced here (not in the UI):
* passwords are stored only as PBKDF2 hashes; new and reset passwords are
  random, shown once, and must be changed at first sign-in
* an administrator cannot change their own role or disable themselves
* the last active administrator can never be demoted or disabled
* usernames are restricted to [a-z0-9._-], 3-32 characters
Every change is written to the hash-chained audit log by the API layer.

Swap point: with AUTH_MODE=jwt and an external identity provider (Keycloak / AD),
accounts are managed there and this store is not used for sign-in.
"""
from __future__ import annotations

import re
import secrets
import sqlite3
import threading
import time
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from app.core.config import get_settings
from app.core.errors import AuthorizationError, InvalidRequestError
from app.security.rbac import Role

USERNAME_RE = re.compile(r"^[a-z0-9._-]{3,32}$")
MIN_PASSWORD = 12


@dataclass
class Account:
    username: str
    name: str
    role: Role
    department: str
    password_hash: str
    disabled: bool
    must_change_password: bool
    created_at: float
    created_by: str
    last_login_at: float | None
    last_login_ip: str | None

    def public(self) -> dict:
        return {"username": self.username, "name": self.name, "role": self.role.value, "department": self.department,
                "disabled": self.disabled, "must_change_password": self.must_change_password,
                "created_at": self.created_at, "created_by": self.created_by,
                "last_login_at": self.last_login_at, "last_login_ip": self.last_login_ip}


def generate_password() -> str:
    return secrets.token_urlsafe(12)  # ~16 characters, shown once


def check_password_policy(pw: str) -> None:
    if len(pw) < MIN_PASSWORD:
        raise InvalidRequestError(f"password must be at least {MIN_PASSWORD} characters")
    if pw.isdigit() or pw.isalpha() or pw.lower() in {"password1234", "changeme1234"}:
        raise InvalidRequestError("password must mix letters with digits or symbols")


class AccountStore:
    COLS = ("username, name, role, department, password_hash, disabled, must_change_password, created_at, "
            "created_by, last_login_at, last_login_ip")

    def __init__(self, path: Path):
        from app.security.auth import hash_password  # local import: auth imports this module

        self._hash = hash_password
        path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.lock = threading.Lock()
        with self.lock:
            self.conn.execute("""CREATE TABLE IF NOT EXISTS accounts (
                username TEXT PRIMARY KEY, name TEXT, role TEXT, department TEXT, password_hash TEXT,
                disabled INTEGER DEFAULT 0, must_change_password INTEGER DEFAULT 0, created_at REAL,
                created_by TEXT, last_login_at REAL, last_login_ip TEXT)""")
            self.conn.commit()
        self._seed()

    def _seed(self) -> None:
        """Demo accounts on first start; their passwords follow settings (production requires real ones)."""
        s = get_settings()
        demo = [("viewer", "Nimal Perera", Role.VIEWER, "retail", s.demo_viewer_password or "viewer123"),
                ("analyst", "Ayesha Fernando", Role.ANALYST, "payments", s.demo_analyst_password or "analyst123"),
                ("admin", "Kasun Silva", Role.ADMIN, "technology", s.demo_admin_password or "admin123")]
        with self.lock:
            if self.conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]:
                return
            for u, n, r, d, p in demo:
                self.conn.execute("INSERT INTO accounts VALUES (?,?,?,?,?,0,0,?,?,NULL,NULL)",
                                  (u, n, r.value, d, self._hash(p), time.time(), "system"))
            self.conn.commit()

    def _row(self, r) -> Account:
        return Account(r[0], r[1], Role(r[2]), r[3], r[4], bool(r[5]), bool(r[6]), r[7], r[8], r[9], r[10])

    # ------------------------------------------------------------ reads
    def get(self, username: str) -> Account | None:
        with self.lock:
            r = self.conn.execute(f"SELECT {self.COLS} FROM accounts WHERE username=?", (username,)).fetchone()
        return self._row(r) if r else None

    def list(self) -> list[Account]:
        with self.lock:
            rows = self.conn.execute(f"SELECT {self.COLS} FROM accounts ORDER BY username").fetchall()
        return [self._row(r) for r in rows]

    def _active_admins(self) -> list[str]:
        with self.lock:
            return [r[0] for r in self.conn.execute(
                "SELECT username FROM accounts WHERE role='admin' AND disabled=0").fetchall()]

    # ------------------------------------------------------------ writes
    def create(self, username: str, name: str, role: Role, department: str, created_by: str) -> tuple[Account, str]:
        username = username.strip().lower()
        if not USERNAME_RE.match(username):
            raise InvalidRequestError("username must be 3-32 characters: a-z, 0-9, dot, dash, underscore")
        if self.get(username):
            raise InvalidRequestError("username already exists")
        temp = generate_password()
        with self.lock:
            self.conn.execute("INSERT INTO accounts VALUES (?,?,?,?,?,0,1,?,?,NULL,NULL)",
                              (username, name.strip()[:80], Role(role).value, department.strip().lower()[:40],
                               self._hash(temp), time.time(), created_by))
            self.conn.commit()
        return self.get(username), temp

    def update(self, username: str, actor: str, *, name: str | None = None, role: Role | None = None,
               department: str | None = None, disabled: bool | None = None) -> tuple[Account, list[str]]:
        acc = self.get(username)
        if acc is None:
            raise InvalidRequestError("no such account")
        changes = []
        if username == actor and (role is not None and Role(role) != acc.role or disabled):
            raise AuthorizationError("you cannot change your own role or disable your own account")
        demoting = role is not None and acc.role == Role.ADMIN and Role(role) != Role.ADMIN
        if (demoting or disabled) and acc.role == Role.ADMIN and self._active_admins() == [username]:
            raise AuthorizationError("the last active administrator cannot be demoted or disabled")
        fields = {}
        if name is not None and name.strip() != acc.name:
            fields["name"] = name.strip()[:80]
        if department is not None and department.strip().lower() != acc.department:
            fields["department"] = department.strip().lower()[:40]
        if role is not None and Role(role) != acc.role:
            fields["role"] = Role(role).value
        if disabled is not None and disabled != acc.disabled:
            fields["disabled"] = int(disabled)
        if fields:
            with self.lock:
                self.conn.execute(f"UPDATE accounts SET {', '.join(f'{k}=?' for k in fields)} WHERE username=?",
                                  (*fields.values(), username))
                self.conn.commit()
            changes = [f"{k}: {getattr(acc, k).value if k == 'role' else getattr(acc, k)} -> {v}"
                       for k, v in fields.items()]
        return self.get(username), changes

    def reset_password(self, username: str) -> str:
        if self.get(username) is None:
            raise InvalidRequestError("no such account")
        temp = generate_password()
        with self.lock:
            self.conn.execute("UPDATE accounts SET password_hash=?, must_change_password=1 WHERE username=?",
                              (self._hash(temp), username))
            self.conn.commit()
        return temp

    def set_password(self, username: str, new_password: str) -> None:
        check_password_policy(new_password)
        with self.lock:
            self.conn.execute("UPDATE accounts SET password_hash=?, must_change_password=0 WHERE username=?",
                              (self._hash(new_password), username))
            self.conn.commit()

    def record_login(self, username: str, ip: str) -> None:
        with self.lock:
            self.conn.execute("UPDATE accounts SET last_login_at=?, last_login_ip=? WHERE username=?",
                              (time.time(), ip, username))
            self.conn.commit()


@lru_cache
def get_accounts() -> AccountStore:
    return AccountStore(get_settings().sqlite_path.with_name("accounts.db"))
