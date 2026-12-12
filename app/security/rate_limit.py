"""Token-bucket rate limiting, per user, thresholds configurable per role.

capacity  = burst size; refill_rate = sustained tokens/second.
Requests can cost more than one token (deep research costs more than a
lookup), so expensive recursive work is limited proportionally.

Backend is pluggable: `RedisBucketStore` (atomic Lua script, global across all
API replicas) when REDIS_URL is set, otherwise `InMemoryBucketStore` for a
single local process. An unreachable store fails closed (429).
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import Protocol

from app.core.config import get_settings
from app.core.errors import RateLimitError, StoreUnavailableError
from app.core.logging import get_logger

log = get_logger(__name__)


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


TOKEN_BUCKET_LUA = """
local cap, rate, cost, now = tonumber(ARGV[1]), tonumber(ARGV[2]), tonumber(ARGV[3]), tonumber(ARGV[4])
local b = redis.call('HMGET', KEYS[1], 't', 'u')
local tokens = tonumber(b[1]) or cap
local updated = tonumber(b[2]) or now
tokens = math.min(cap, tokens + math.max(0, now - updated) * rate)
local ok, retry = 0, 0
if tokens >= cost then tokens = tokens - cost; ok = 1 elseif rate > 0 then retry = (cost - tokens) / rate else retry = 60 end
redis.call('HSET', KEYS[1], 't', tokens, 'u', now)
redis.call('EXPIRE', KEYS[1], math.ceil(cap / math.max(rate, 0.001)) + 60)
return {ok, tostring(tokens), tostring(retry)}
"""


class RedisBucketStore:
    """Global token buckets shared by every API replica. The refill-and-take runs as
    one Lua script, so it is atomic: two replicas can never spend the same token."""

    def __init__(self, url: str):
        import redis.asyncio as aioredis

        self.r = aioredis.Redis.from_url(url, decode_responses=True, socket_timeout=2, socket_connect_timeout=2)
        self.script = self.r.register_script(TOKEN_BUCKET_LUA)

    async def take(self, key, cost, capacity, refill):
        ok, remaining, retry = await self.script(keys=[f"rl:{key}"], args=[capacity, refill, cost, time.time()])
        return bool(int(ok)), float(remaining), float(retry)


class RateLimiter:
    def __init__(self, store: BucketStore | None = None):
        if store is None:
            url = get_settings().redis_url
            store = RedisBucketStore(url) if url else InMemoryBucketStore()
        self.store = store

    async def check(self, user_id: str, role: str, cost: float = 1.0) -> float:
        capacity, refill = get_settings().bucket(role)
        try:
            ok, remaining, retry_after = await self.store.take(f"user:{user_id}", cost, capacity, refill)
        except Exception as exc:  # limiter store unreachable: fail CLOSED rather than allow unlimited traffic
            log.error("rate_limit.store_error", error=f"{type(exc).__name__}: {exc}"[:300])
            raise StoreUnavailableError("rate-limit store unreachable (failing closed)") from None
        if not ok:
            raise RateLimitError(retry_after)
        return remaining


limiter = RateLimiter()
