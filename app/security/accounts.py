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

import json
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
    clearance: str | None = None          # None = role maximum
    departments: list[str] | None = None  # None = all
    doc_types: list[str] | None = None    # None = all

    @property
    def scope(self):
        from app.security.knowledge import build_scope

        return build_scope(self.role, self.clearance, self.departments, self.doc_types)

    def public(self) -> dict:
        return {"username": self.username, "name": self.name, "role": self.role.value, "department": self.department,
                "disabled": self.disabled, "must_change_password": self.must_change_password,
                "created_at": self.created_at, "created_by": self.created_by,
                "last_login_at": self.last_login_at, "last_login_ip": self.last_login_ip,
                "knowledge": self.scope.as_dict()}


def generate_password() -> str:
    return secrets.token_urlsafe(12)  # ~16 characters, shown once


def check_password_policy(pw: str) -> None:
    if len(pw) < MIN_PASSWORD:
        raise InvalidRequestError(f"password must be at least {MIN_PASSWORD} characters")
    if pw.isdigit() or pw.isalpha() or pw.lower() in {"password1234", "changeme1234"}:
        raise InvalidRequestError("password must mix letters with digits or symbols")


class AccountStore:
    # Every SQL statement is fixed text: no table or column name is ever built from data.
    _SELECT = ("SELECT username, name, role, department, password_hash, disabled, must_change_password, created_at, "
               "created_by, last_login_at, last_login_ip, clearance, departments, doc_types FROM accounts")
    _SQL_GET = _SELECT + " WHERE username=?"
    _SQL_LIST = _SELECT + " ORDER BY username"
    _SQL_INSERT = ("INSERT INTO accounts (username, name, role, department, password_hash, disabled, "
                   "must_change_password, created_at, created_by, last_login_at, last_login_ip, clearance, "
                   "departments, doc_types) VALUES (?,?,?,?,?,0,?,?,?,NULL,NULL,NULL,NULL,NULL)")
    _SQL_UPDATE = {  # one fixed statement per column an administrator may change
        "name": "UPDATE accounts SET name=? WHERE username=?",
        "role": "UPDATE accounts SET role=? WHERE username=?",
        "department": "UPDATE accounts SET department=? WHERE username=?",
        "disabled": "UPDATE accounts SET disabled=? WHERE username=?",
        "clearance": "UPDATE accounts SET clearance=? WHERE username=?",
        "departments": "UPDATE accounts SET departments=? WHERE username=?",
        "doc_types": "UPDATE accounts SET doc_types=? WHERE username=?",
    }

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
            have = {r[1] for r in self.conn.execute("PRAGMA table_info(accounts)")}
            for col in ("clearance", "departments", "doc_types"):  # migration for existing databases
                if col not in have:
                    self.conn.execute(f"ALTER TABLE accounts ADD COLUMN {col} TEXT")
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
                self.conn.execute(self._SQL_INSERT, (u, n, r.value, d, self._hash(p), 0, time.time(), "system"))
            self.conn.commit()

    def _row(self, r) -> Account:
        return Account(r[0], r[1], Role(r[2]), r[3], r[4], bool(r[5]), bool(r[6]), r[7], r[8], r[9], r[10],
                       r[11], json.loads(r[12]) if r[12] else None, json.loads(r[13]) if r[13] else None)

    # ------------------------------------------------------------ reads
    def get(self, username: str) -> Account | None:
        with self.lock:
            r = self.conn.execute(self._SQL_GET, (username,)).fetchone()
        return self._row(r) if r else None

    def list(self) -> list[Account]:
        with self.lock:
            rows = self.conn.execute(self._SQL_LIST).fetchall()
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
            self.conn.execute(self._SQL_INSERT, (username, name.strip()[:80], Role(role).value,
                                                 department.strip().lower()[:40], self._hash(temp), 1, time.time(),
                                                 created_by))
            self.conn.commit()
        return self.get(username), temp

    def update(self, username: str, actor: str, *, name: str | None = None, role: Role | None = None,
               department: str | None = None, disabled: bool | None = None, clearance: str | None = None,
               departments: list[str] | None = None, doc_types: list[str] | None = None) -> tuple[Account, list[str]]:
        """clearance 'max' = role maximum; departments/doc_types [] or ['all'] = all."""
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
        from app.security.knowledge import DEPARTMENTS, DOC_TYPES, role_max_level
        from app.security.rbac import ACCESS_LEVELS

        if clearance is not None:
            new_role = Role(fields.get("role", acc.role.value))
            if clearance == "max":
                value = None
            elif clearance not in ACCESS_LEVELS:
                raise InvalidRequestError(f"clearance must be one of {ACCESS_LEVELS}")
            elif ACCESS_LEVELS.index(clearance) > ACCESS_LEVELS.index(role_max_level(new_role)):
                raise InvalidRequestError(f"clearance '{clearance}' is above the {new_role.value} role's maximum")
            else:
                value = clearance
            if value != acc.clearance:
                fields["clearance"] = value
        for key, allowed, cur in (("departments", DEPARTMENTS, acc.departments), ("doc_types", DOC_TYPES, acc.doc_types)):
            val = {"departments": departments, "doc_types": doc_types}[key]
            if val is None:
                continue
            chosen = sorted(set(val) - {"all"})
            if bad := [v for v in chosen if v not in allowed]:
                raise InvalidRequestError(f"unknown {key}: {', '.join(bad)}")
            new = chosen or None
            if new != cur:
                fields[key] = json.dumps(new) if new else None
        if fields:
            with self.lock:
                for k, v in fields.items():  # one transaction; unknown columns are impossible (KeyError)
                    self.conn.execute(self._SQL_UPDATE[k], (v.value if isinstance(v, Role) else v, username))
                self.conn.commit()
            def show(k, v):
                if k == "role":
                    return v.value if isinstance(v, Role) else v
                if k in ("departments", "doc_types"):
                    v = json.loads(v) if isinstance(v, str) else v
                    return ",".join(v) if v else "all"
                if k == "clearance":
                    return v or "role maximum"
                return v
            changes = [f"{k}: {show(k, getattr(acc, k))} -> {show(k, v)}" for k, v in fields.items()]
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
