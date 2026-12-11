"""Token-bucket rate limiting, per user, thresholds configurable per role.

capacity  = burst size; refill_rate = sustained tokens/second.
Requests can cost more than one token (deep research costs more than a
lookup), so expensive recursive work is limited proportionally.

Backend is pluggable: `InMemoryBucketStore` for a single API replica; a Redis
implementation (atomic Lua script) is the drop-in for horizontally scaled
deployments - only `BucketStore.take()` must be provided.
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import Protocol

from app.core.config import get_settings
from app.core.errors import RateLimitError


@dataclass
class Bucket:
    capacity: float
    refill_rate: float
    tokens: float
    updated: float


class BucketStore(Protocol):
    async def take(self, key: str, cost: float, capacity: float, refill: float) -> tuple[bool, float, float]: ...


class InMemoryBucketStore:
    def __init__(self):
        self._buckets: dict[str, Bucket] = {}
        self._lock = asyncio.Lock()

    async def take(self, key, cost, capacity, refill):
        async with self._lock:
            now = time.monotonic()
            b = self._buckets.get(key)
            if b is None or b.capacity != capacity or b.refill_rate != refill:
                b = self._buckets[key] = Bucket(capacity, refill, capacity, now)
            b.tokens = min(b.capacity, b.tokens + (now - b.updated) * b.refill_rate)
            b.updated = now
            if b.tokens >= cost:
                b.tokens -= cost
                return True, b.tokens, 0.0
            retry_after = (cost - b.tokens) / b.refill_rate if b.refill_rate > 0 else 60.0
            return False, b.tokens, retry_after


class RateLimiter:
    def __init__(self, store: BucketStore | None = None):
        self.store = store or InMemoryBucketStore()

    async def check(self, user_id: str, role: str, cost: float = 1.0) -> float:
        capacity, refill = get_settings().bucket(role)
        ok, remaining, retry_after = await self.store.take(f"user:{user_id}", cost, capacity, refill)
        if not ok:
            raise RateLimitError(retry_after)
        return remaining


limiter = RateLimiter()
