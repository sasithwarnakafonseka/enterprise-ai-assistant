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
        await asyncio.to_thread(self._exec, "INSERT INTO interactions VALUES (?,?,?,?,?,?)",
                                (user_id, session_id, question[:500], intent, answer[:300], time.time()))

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
