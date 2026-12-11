"""Enterprise data MCP server (dummy data) - an independently deployable service.

    python -m app.mcp_server.server            # stdio (spawned by the API)
    python -m app.mcp_server.server --http     # streamable HTTP on :8001 (docker compose)

Security (defence in depth - the server never trusts the caller):
* server-side input validation independent of the client
* HTTP mode: service-to-service bearer token (MCP_SERVICE_TOKEN, constant-time
  compare) and DNS-rebinding protection with an allowed-hosts list
* only exposed on the internal docker network (not published to the host)
"""
from __future__ import annotations

import hmac
import os
import re
import sys

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings

ALLOWED_HOSTS = os.getenv("MCP_ALLOWED_HOSTS", "mcp:8001,localhost:8001,127.0.0.1:8001").split(",")
BIND_HOST = os.getenv("MCP_BIND_HOST", "127.0.0.1")  # compose sets 0.0.0.0 on the internal network
mcp = FastMCP("enterprise-data", host=BIND_HOST, port=8001,
              transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=True,
                                                           allowed_hosts=ALLOWED_HOSTS))

EMPLOYEES = [
    {"id": "E1001", "name": "Ruwan Jayasinghe", "title": "Payments SRE Lead", "department": "payments", "email": "ruwan.j@serendib.example", "on_call": True},
    {"id": "E1002", "name": "Dilani Wickramasinghe", "title": "Head of IT Operations", "department": "operations", "email": "dilani.w@serendib.example", "on_call": False},
    {"id": "E1003", "name": "Tharindu Bandara", "title": "Network Ops Lead", "department": "operations", "email": "tharindu.b@serendib.example", "on_call": True},
    {"id": "E1004", "name": "Shehani de Silva", "title": "Release Engineering Lead", "department": "technology", "email": "shehani.d@serendib.example", "on_call": False},
    {"id": "E1005", "name": "Mohamed Rizwan", "title": "Information Security Manager", "department": "security", "email": "rizwan.m@serendib.example", "on_call": False},
    {"id": "E1006", "name": "Ishara Gunawardena", "title": "Card Products Manager", "department": "cards", "email": "ishara.g@serendib.example", "on_call": False},
]
SERVICES = [
    {"service": "Card Switch", "owner": "Payments SRE", "tier": 1, "slo": "99.95%", "status": "operational", "dependencies": ["Authorisation DB", "HSM"]},
    {"service": "Payment Gateway", "owner": "Payments SRE", "tier": 1, "slo": "99.95%", "status": "degraded", "dependencies": ["Card networks", "Fraud engine"]},
    {"service": "Interbank Gateway", "owner": "Platform Team", "tier": 1, "slo": "99.9%", "status": "operational", "dependencies": ["CEFTS", "PKI"]},
    {"service": "Merchant Routing", "owner": "Payments SRE", "tier": 2, "slo": "99.9%", "status": "operational", "dependencies": ["Routing table store"]},
    {"service": "Core Banking Batch", "owner": "Core Banking Team", "tier": 1, "slo": "99.9%", "status": "operational", "dependencies": ["Core banking DB"]},
    {"service": "Mobile API", "owner": "Digital Channels", "tier": 1, "slo": "99.9%", "status": "operational", "dependencies": ["Session cache", "ESB"]},
]
INCIDENTS = [
    {"id": "INC-2026-072", "system": "Payment Gateway", "severity": "SEV1", "date": "2026-10-03", "status": "closed", "mttr_min": 58},
    {"id": "INC-2026-079", "system": "Core Banking Batch", "severity": "SEV2", "date": "2026-11-12", "status": "closed", "mttr_min": 130},
    {"id": "INC-2026-083", "system": "Card Switch", "severity": "SEV1", "date": "2026-11-27", "status": "monitoring", "mttr_min": 44},
    {"id": "INC-2026-090", "system": "Payment Gateway", "severity": "SEV3", "date": "2026-12-09", "status": "open", "mttr_min": None},
]

SAFE_TEXT = re.compile(r"^[\w\s.\-@']{0,60}$")


def _clean(value: str, field: str) -> str:
    value = (value or "").strip()
    if not SAFE_TEXT.match(value):
        raise ValueError(f"invalid characters in {field}")
    return value.lower()


@mcp.tool()
def employee_directory(name: str = "", department: str = "") -> list[dict]:
    """Look up employees by (partial) name and/or department. Returns contact and on-call info."""
    n, d = _clean(name, "name"), _clean(department, "department")
    rows = [e for e in EMPLOYEES if (not n or n in e["name"].lower()) and (not d or d == e["department"])]
    return rows[:10]


@mcp.tool()
def service_catalog(service: str = "") -> list[dict]:
    """Return service ownership, tier, SLO, current status and dependencies."""
    s = _clean(service, "service")
    return [x for x in SERVICES if not s or s in x["service"].lower()][:10]


@mcp.tool()
def incident_records(system: str = "", status: str = "") -> list[dict]:
    """Return live incident tracker records, optionally filtered by system or status."""
    sy, st = _clean(system, "system"), _clean(status, "status")
    return [i for i in INCIDENTS if (not sy or sy in i["system"].lower()) and (not st or st == i["status"])][:20]


class ServiceTokenMiddleware:
    """Rejects HTTP calls without the shared service token (when one is configured)."""

    def __init__(self, app, token: str):
        self.app, self.token = app, token.encode()

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and self.token:
            auth = dict(scope.get("headers", [])).get(b"authorization", b"")
            if not hmac.compare_digest(auth, b"Bearer " + self.token):
                await send({"type": "http.response.start", "status": 401,
                            "headers": [(b"content-type", b"application/json")]})
                await send({"type": "http.response.body", "body": b'{"error":"unauthorized"}'})
                return
        await self.app(scope, receive, send)


if __name__ == "__main__":
    if "--http" in sys.argv:
        import uvicorn

        token = os.getenv("MCP_SERVICE_TOKEN", "")
        uvicorn.run(ServiceTokenMiddleware(mcp.streamable_http_app(), token), host=BIND_HOST, port=8001)
    else:
        mcp.run(transport="stdio")
