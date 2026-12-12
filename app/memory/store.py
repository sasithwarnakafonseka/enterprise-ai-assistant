"""Memory design (see docs/MEMORY.md).

Three tiers, each with a different lifetime and purpose:

1. Working memory   - LangGraph state for the current turn (evidence, plan...).
2. Session memory   - conversation messages persisted by the LangGraph
                      checkpointer per thread (= user + session id), plus a
                      rolling summary so context stays bounded on long chats.
3. Long-term memory - per-user SQLite store: stated facts/preferences ("I work
                      in payments") and past questions. Retrieved by relevance
                      each turn; survives restarts and new sessions.

Isolation: every key is scoped by the authenticated user id; one user's memory
can never be loaded into another user's context. Facts are stored only from
the user's own messages (never from retrieved documents) to avoid memory
poisoning via indirect prompt injection.
"""
from __future__ import annotations

import asyncio
import re
import sqlite3
import threading
import time
from functools import lru_cache
from pathlib import Path

from app.core.config import get_settings
from app.retrieval.sparse import tokenize
from app.security.content_guard import scan

FACT_PATTERNS = [
    re.compile(r"(?i)\bi (?:work|am working) (?:in|on|for) (?:the )?([\w\s-]{3,40}?)(?: team)?(?:[.,!]|$)"),
    re.compile(r"(?i)\bmy (?:team|department) is ([\w\s-]{3,40}?)(?:[.,!]|$)"),
    re.compile(r"(?i)\bi(?: am|'m) (?:a|an|the) ([\w\s-]{3,40}?)(?:[.,!]|$)"),
    re.compile(r"(?i)\bi prefer ([\w\s,-]{3,60}?)(?:[.!]|$)"),
    re.compile(r"(?i)\bplease (?:always|keep) ([\w\s,-]{3,60}?)(?:[.!]|$)"),
]


class LongTermMemory:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.lock = threading.Lock()
        with self.lock:
            self.conn.executescript("""
            CREATE TABLE IF NOT EXISTS facts (user_id TEXT, fact TEXT, ts REAL, UNIQUE(user_id, fact));
            CREATE TABLE IF NOT EXISTS interactions (user_id TEXT, session_id TEXT, question TEXT, intent TEXT,
                                                     answer_preview TEXT, ts REAL);
            CREATE TABLE IF NOT EXISTS feedback (run_id TEXT, user_id TEXT, session_id TEXT, score INTEGER,
                                                 comment TEXT, ts REAL);""")
            cols = {r[1] for r in self.conn.execute("PRAGMA table_info(interactions)")}
            if "answer" not in cols:  # migration: keep the full (already redacted) answer for chat history
                self.conn.execute("ALTER TABLE interactions ADD COLUMN answer TEXT")
            self.conn.execute("CREATE INDEX IF NOT EXISTS ix_interactions_user_session "
                              "ON interactions(user_id, session_id, ts)")
            self.conn.commit()
            self._scrub_personal_data()

    def _scrub_personal_data(self) -> None:
        """One-off clean-up: redact personal data in rows stored before input redaction existed (idempotent)."""
        from app.security.redaction import find_sensitive, redact

        rows = self.conn.execute("SELECT rowid, question, answer_preview, answer FROM interactions").fetchall()
        fixed = 0
        for rowid, q, prev, ans in rows:
            if any(find_sensitive(t or "") for t in (q, prev, ans)):
                self.conn.execute("UPDATE interactions SET question=?, answer_preview=?, answer=? WHERE rowid=?",
                                  (redact(q or ""), redact(prev or ""), redact(ans) if ans else ans, rowid))
                fixed += 1
        if fixed:
            self.conn.commit()

    # ------------------------------------------------------------ writes
    def _exec(self, sql: str, params: tuple) -> None:
        with self.lock:
            self.conn.execute(sql, params)
            self.conn.commit()

    @staticmethod
    def extract_facts(message: str) -> list[str]:
        if scan(message).suspicious:  # never memorise injection attempts
            return []
        facts = []
        for rx in FACT_PATTERNS:
            for m in rx.finditer(message):
                facts.append(m.group(0).strip(" .,!"))
        return facts[:3]

    async def add_facts(self, user_id: str, facts: list[str]) -> None:
        for f in facts:
            await asyncio.to_thread(self._exec, "INSERT OR IGNORE INTO facts VALUES (?,?,?)", (user_id, f, time.time()))

    async def add_interaction(self, user_id: str, session_id: str, question: str, intent: str, answer: str) -> None:
        await asyncio.to_thread(
            self._exec, "INSERT INTO interactions (user_id, session_id, question, intent, answer_preview, ts, answer) "
                        "VALUES (?,?,?,?,?,?,?)",
            (user_id, session_id, question[:2000], intent, answer[:300], time.time(), answer[:20000]))

    async def add_feedback(self, run_id: str, user_id: str, session_id: str, score: int, comment: str) -> None:
        await asyncio.to_thread(self._exec, "INSERT INTO feedback VALUES (?,?,?,?,?,?)",
                                (run_id, user_id, session_id, score, comment[:500], time.time()))

    async def forget_user(self, user_id: str) -> None:
        await asyncio.to_thread(self._exec, "DELETE FROM facts WHERE user_id = ?", (user_id,))
        await asyncio.to_thread(self._exec, "DELETE FROM interactions WHERE user_id = ?", (user_id,))

    # ------------------------------------------------------------ reads
    def _query(self, sql: str, params: tuple) -> list[tuple]:
        with self.lock:
            return self.conn.execute(sql, params).fetchall()

    async def recall(self, user_id: str, question: str, session_id: str, k: int = 3) -> dict:
        facts = [r[0] for r in await asyncio.to_thread(
            self._query, "SELECT fact FROM facts WHERE user_id=? ORDER BY ts DESC LIMIT 10", (user_id,))]
        rows = await asyncio.to_thread(
            self._query, "SELECT question, intent, answer_preview, session_id FROM interactions WHERE user_id=? "
                         "ORDER BY ts DESC LIMIT 200", (user_id,))
        q = set(tokenize(question))
        scored = []
        for question_, intent, preview, sid in rows:
            overlap = len(q & set(tokenize(question_))) / max(len(q), 1)
            if overlap >= 0.3 and question_.strip().lower() != question.strip().lower():
                scored.append((overlap, {"question": question_, "intent": intent, "answer_preview": preview,
                                         "same_session": sid == session_id}))
        scored.sort(key=lambda x: x[0], reverse=True)
        return {"facts": facts, "related_history": [s for _, s in scored[:k]]}

    async def history(self, user_id: str, limit: int = 50) -> list[dict]:
        rows = await asyncio.to_thread(
            self._query, "SELECT ts, session_id, intent, question, answer_preview FROM interactions WHERE user_id=? "
                         "ORDER BY ts DESC LIMIT ?", (user_id, limit))
        return [dict(zip(("ts", "session_id", "intent", "question", "answer_preview"), r)) for r in rows]

    async def conversations(self, user_id: str, limit: int = 30) -> list[dict]:
        """The caller's own conversations, newest first. Title = first question."""
        rows = await asyncio.to_thread(
            self._query,
            "SELECT session_id, MIN(ts), MAX(ts), COUNT(*), "
            "(SELECT question FROM interactions i2 WHERE i2.user_id = i.user_id AND i2.session_id = i.session_id "
            " ORDER BY ts ASC LIMIT 1) "
            "FROM interactions i WHERE user_id = ? AND session_id != '' GROUP BY session_id "
            "ORDER BY MAX(ts) DESC LIMIT ?", (user_id, limit))
        return [{"session_id": s, "started": a, "last": b, "turns": n, "title": (t or "")[:80]}
                for s, a, b, n, t in rows]

    async def conversation(self, user_id: str, session_id: str, limit: int = 200) -> list[dict]:
        """Messages of ONE of the caller's conversations (user_id is always part of the query: no cross-user reads)."""
        rows = await asyncio.to_thread(
            self._query, "SELECT ts, question, COALESCE(answer, answer_preview), intent FROM interactions "
                         "WHERE user_id = ? AND session_id = ? ORDER BY ts ASC LIMIT ?", (user_id, session_id, limit))
        return [{"ts": t, "question": q, "answer": a, "intent": i} for t, q, a, i in rows]

    async def delete_conversation(self, user_id: str, session_id: str) -> int:
        def run():
            with self.lock:
                cur = self.conn.execute("DELETE FROM interactions WHERE user_id = ? AND session_id = ?",
                                        (user_id, session_id))
                self.conn.commit()
                return cur.rowcount
        return await asyncio.to_thread(run)

    async def feedback_for(self, user_id: str) -> dict:
        rows = await asyncio.to_thread(self._query, "SELECT score, COUNT(*) FROM feedback WHERE user_id=? GROUP BY score",
                                       (user_id,))
        return {("positive" if s > 0 else "negative"): c for s, c in rows}

    async def feedback_stats(self) -> dict:
        rows = await asyncio.to_thread(self._query, "SELECT score, COUNT(*) FROM feedback GROUP BY score", ())
        return {str(score): count for score, count in rows}


@lru_cache
def get_memory() -> LongTermMemory:
    return LongTermMemory(get_settings().sqlite_path)
