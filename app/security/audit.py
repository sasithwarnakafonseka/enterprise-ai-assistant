"""Tamper-evident audit log (hash chain).

Each entry stores sha256(prev_hash + canonical entry). Editing or deleting any
row breaks the chain, which `verify()` detects. Records: logins, denied
actions, tool executions, approvals, security blocks, admin changes.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import sqlite3
import threading
import time
from functools import lru_cache
from pathlib import Path

from app.core.config import get_settings
from app.security.redaction import redact_obj

GENESIS = "0" * 64


class AuditLog:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.lock = threading.Lock()
        self.conn.execute("""CREATE TABLE IF NOT EXISTS audit (
            seq INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, actor TEXT, role TEXT, action TEXT,
            outcome TEXT, detail TEXT, prev_hash TEXT, hash TEXT)""")
        self.conn.commit()

    @staticmethod
    def _digest(prev: str, row: dict) -> str:
        return hashlib.sha256((prev + json.dumps(row, sort_keys=True)).encode()).hexdigest()

    def _write(self, actor: str, role: str, action: str, outcome: str, detail: dict) -> None:
        with self.lock:
            last = self.conn.execute("SELECT hash FROM audit ORDER BY seq DESC LIMIT 1").fetchone()
            prev = last[0] if last else GENESIS
            row = {"ts": round(time.time(), 3), "actor": actor, "role": role, "action": action,
                   "outcome": outcome, "detail": json.dumps(redact_obj(detail), default=str)[:4000]}
            self.conn.execute("INSERT INTO audit (ts, actor, role, action, outcome, detail, prev_hash, hash) "
                              "VALUES (:ts,:actor,:role,:action,:outcome,:detail,:prev,:hash)",
                              {**row, "prev": prev, "hash": self._digest(prev, row)})
            self.conn.commit()

    async def record(self, actor: str, role: str, action: str, outcome: str, **detail) -> None:
        await asyncio.to_thread(self._write, actor, role, action, outcome, detail)

    def tail(self, n: int = 50) -> list[dict]:
        cur = self.conn.execute("SELECT seq, ts, actor, role, action, outcome, detail, hash FROM audit "
                                "ORDER BY seq DESC LIMIT ?", (n,))
        cols = [c[0] for c in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]

    def verify(self) -> dict:
        prev, count = GENESIS, 0
        for ts, actor, role, action, outcome, detail, prev_hash, h in self.conn.execute(
                "SELECT ts, actor, role, action, outcome, detail, prev_hash, hash FROM audit ORDER BY seq"):
            row = {"ts": ts, "actor": actor, "role": role, "action": action, "outcome": outcome, "detail": detail}
            if prev_hash != prev or self._digest(prev, row) != h:
                return {"valid": False, "broken_at": count + 1, "entries": count}
            prev, count = h, count + 1
        return {"valid": True, "entries": count}


@lru_cache
def get_audit() -> AuditLog:
    return AuditLog(get_settings().sqlite_path.with_name("audit.db"))
