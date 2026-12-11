"""MCP client with transport switch (stdio | http), timeouts and a circuit breaker.

Circuit breaker: after 3 consecutive failures the breaker opens for 30s and
calls fail fast with MCPError instead of piling up timeouts (prevents one
dependency outage from cascading into slow turns for everyone).
"""
from __future__ import annotations

import asyncio
import json
import sys
import time

from langsmith import traceable

from app.core import chaos
from app.core.config import get_settings
from app.core.errors import MCPError
from app.core.logging import get_logger

log = get_logger(__name__)


class CircuitBreaker:
    def __init__(self, threshold: int = 3, cooldown: float = 30.0):
        self.threshold, self.cooldown = threshold, cooldown
        self.failures, self.opened_at = 0, 0.0

    @property
    def open(self) -> bool:
        if self.failures >= self.threshold and time.monotonic() - self.opened_at < self.cooldown:
            return True
        if self.failures >= self.threshold:  # half-open: allow a probe
            self.failures = self.threshold - 1
        return False

    def success(self) -> None:
        self.failures = 0

    def failure(self) -> None:
        self.failures += 1
        if self.failures >= self.threshold:
            self.opened_at = time.monotonic()


breaker = CircuitBreaker()


async def _call_stdio(tool: str, args: dict):
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    params = StdioServerParameters(command=sys.executable, args=["-m", "app.mcp_server.server"])
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            return await session.call_tool(tool, args)


async def _call_http(tool: str, args: dict):
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client

    s = get_settings()
    headers = {"Authorization": f"Bearer {s.mcp_service_token}"} if s.mcp_service_token else None
    async with streamablehttp_client(s.mcp_http_url, headers=headers) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            return await session.call_tool(tool, args)


@traceable(run_type="tool", name="mcp_call")
async def call_mcp_tool(tool: str, args: dict, timeout: float | None = None):
    s = get_settings()
    if chaos.is_active("mcp"):
        raise MCPError("simulated MCP outage (chaos mode)")
    if breaker.open:
        raise MCPError("MCP circuit breaker open - enterprise data temporarily unavailable")
    call = _call_http if s.mcp_transport == "http" else _call_stdio
    try:
        res = await asyncio.wait_for(call(tool, args), timeout or s.tool_timeout_seconds)
    except Exception as exc:
        breaker.failure()
        log.warning("mcp.failure", tool=tool, error=repr(exc))
        raise MCPError(f"MCP call '{tool}' failed: {type(exc).__name__}") from exc
    breaker.success()
    if getattr(res, "isError", False):
        raise MCPError(f"MCP tool '{tool}' returned an error")
    if getattr(res, "structuredContent", None):
        sc = res.structuredContent
        return sc.get("result", sc) if isinstance(sc, dict) else sc
    texts = [c.text for c in res.content if getattr(c, "type", "") == "text"]
    out = []
    for t in texts:
        try:
            out.append(json.loads(t))
        except json.JSONDecodeError:
            out.append(t)
    return out
