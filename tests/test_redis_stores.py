"""Redis-backed session and rate-limit stores (fakeredis in CI, real Redis in deployment)."""
import fakeredis
import pytest
from fakeredis import aioredis as fake_aioredis

from app.core.errors import RateLimitError
from app.security.rate_limit import TOKEN_BUCKET_LUA, RateLimiter, RedisBucketStore
from app.security.sessions import RedisSessionStore, SessionManager


def _session_manager():
    store = RedisSessionStore.__new__(RedisSessionStore)
    store.r, store.ttl = fakeredis.FakeRedis(decode_responses=True), SessionManager.IDLE_SECONDS
    return SessionManager(store), store


def test_redis_sessions_lifecycle():
    mgr, store = _session_manager()
    sid = mgr.create("analyst", "fp")
    key = __import__("hashlib").sha256(sid.encode()).hexdigest()
    assert store.r.exists(f"sess:{key}") and not store.r.keys(f"*{sid}*")   # only the hash is stored
    assert 0 < store.r.ttl(f"sess:{key}") <= SessionManager.IDLE_SECONDS   # Redis expires idle sessions
    assert mgr.resolve(sid, "fp") == "analyst"
    second = mgr.create("analyst")                                         # shared by every replica
    assert mgr.destroy_user("analyst") == 2
    assert mgr.resolve(sid, "fp") is None and mgr.resolve(second) is None


def test_session_store_outage_fails_closed():
    mgr, store = _session_manager()
    sid = mgr.create("admin")

    def down(*a, **k):
        raise ConnectionError("redis down")

    store.get = down
    assert mgr.resolve(sid) is None


def _bucket_store():
    store = RedisBucketStore.__new__(RedisBucketStore)
    store.r = fake_aioredis.FakeRedis(decode_responses=True)
    store.script = store.r.register_script(TOKEN_BUCKET_LUA)
    return store


async def test_redis_token_bucket_is_global():
    shared = _bucket_store()
    replica_a, replica_b = RateLimiter(shared), RateLimiter(shared)       # two API replicas, one bucket
    for i in range(10):
        await (replica_a if i % 2 else replica_b).check("u1", "viewer")
    with pytest.raises(RateLimitError) as exc:
        await replica_a.check("u1", "viewer")
    assert exc.value.retry_after > 0


async def test_rate_limiter_outage_fails_closed():
    from app.core.errors import StoreUnavailableError

    class Down:
        async def take(self, *a):
            raise ConnectionError("redis down")

    with pytest.raises(StoreUnavailableError):
        await RateLimiter(Down()).check("u2", "viewer")
