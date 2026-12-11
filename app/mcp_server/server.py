"""Enterprise data MCP server (dummy data) - an independently deployable service.

    python -m app.mcp_server.server            # stdio (spawned by the API)
    python -m app.mcp_server.server --http     # streamable HTTP on :8001 (docker compose)

Server-side validation is independent of the client: the server never trusts
that the caller already validated inputs (defence in depth).
"""
from __future__ import annotations

import re
import sys

from mcp.server.fastmcp import FastMCP

__version__ = "1.0.0"

mcp = FastMCP("enterprise-data", host="0.0.0.0", port=8001)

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


if __name__ == "__main__":
    mcp.run(transport="streamable-http" if "--http" in sys.argv else "stdio")
