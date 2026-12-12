"""Public product data for OUR bank only, from the AnybanQ MCP server (anybanq.lk).

AnybanQ lists every Sri Lankan bank. This assistant may only show OUR bank's
data, so the scope is enforced in code, never left to the model:

1. Allow-list of upstream tools. Only tools that can be narrowed to one bank are
   reachable; cross-bank tools (rankings, best-rate tables, comparisons) are not.
2. The `bank` argument is always overwritten with our bank. The model cannot choose another.
3. Every result is filtered again. Any item whose bank is not ours is dropped.
   A fuzzy upstream match such as "Commercial Credit & Finance" is removed too.
4. A whole result that belongs to another bank is rejected.
5. The upstream is untrusted. The host must be on the allow-list and use https.
   Text is scanned for injected instructions, the size is capped, a circuit
   breaker is used, and query text is redacted before it leaves the bank.
"""
from __future__ import annotations

import asyncio
import json
import re
from urllib.parse import urlparse

from langsmith import traceable

from app.core import chaos
from app.core.config import get_settings
from app.core.errors import MCPError
from app.core.logging import get_logger
from app.security.content_guard import sanitize_retrieved
from app.security.redaction import redact
from app.tools.mcp_client import CircuitBreaker

log = get_logger(__name__)
breaker = CircuitBreaker()
MAX_RESULT_CHARS = 60_000

# topic -> upstream tool. Only tools that accept a single bank are listed here.
TOPICS = {
    "products": "search_products",
    "cards": "card_options",
    "loans": "loan_rates",
    "offers": "search_offers",
    "branches": "find_branches",
    "customer_care": "bank_customer_care",
    "bank_codes": "bank_codes",
    "transfer_fees": "cefts_transfer_fees",
    "financials": "bank_financials",
}
BANK_KEYS = ("bank", "bankFullName", "bankName", "institution")


def _norm(name: str) -> str:
    n = re.sub(r"[^a-z ]", " ", name.lower())
    n = re.sub(r"\b(plc|ltd|limited)\b", " ", n)
    return re.sub(r"\s+", " ", n).strip()


def our_bank_names() -> set[str]:
    s = get_settings()
    return {_norm(n) for n in [s.our_bank_name, *s.our_bank_aliases.split(",")] if n.strip()}


def is_our_bank(value: str) -> bool:
    return _norm(str(value)) in our_bank_names()


def _bank_of(d: dict) -> str | None:
    for k in BANK_KEYS:
        v = d.get(k)
        if isinstance(v, str) and v.strip():
            return v
    return None


def scope_to_our_bank(data):
    """Drop every item that belongs to another bank and sanitise every string. Returns (data, dropped)."""
    dropped = 0

    def walk(x):
        nonlocal dropped
        if isinstance(x, dict):
            return {k: walk(v) for k, v in x.items()}
        if isinstance(x, list):
            out = []
            for item in x:
                if isinstance(item, dict) and (b := _bank_of(item)) is not None and not is_our_bank(b):
                    dropped += 1
                    continue
                out.append(walk(item))
            return out
        if isinstance(x, str):
            return sanitize_retrieved(x)[0]
        return x

    if isinstance(data, dict) and (b := _bank_of(data)) is not None and not is_our_bank(b):
        raise MCPError("upstream returned another bank's data - rejected")
    return walk(data), dropped


def _check_url(url: str) -> None:
    s = get_settings()
    u = urlparse(url)
    allowed = {h.strip().lower() for h in s.bank_data_allowed_hosts.split(",") if h.strip()}
    if u.scheme != "https" or (u.hostname or "").lower() not in allowed:
        raise MCPError("bank data source is not on the allow-list")


async def _call(tool: str, args: dict):
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client

    async with streamablehttp_client(get_settings().bank_data_mcp_url) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            return await session.call_tool(tool, args)


def build_args(topic: str, query: str = "", town: str = "", kind: str = "", amount: float | None = None,
               tenure_months: int | None = None, limit: int = 8) -> dict:
    """Upstream arguments. `bank` is always OUR bank; free text is redacted before it leaves."""
    s = get_settings()
    bank = s.our_bank_name
    q = redact(query)[:120] if query else ""
    t = redact(town)[:60] if town else ""
    a: dict = {"bank": bank}
    if topic == "products":
        a |= {"limit": limit, **({"query": q} if q else {}), **({"kind": kind} if kind else {})}
    elif topic == "cards":
        a |= {"limit": limit, **({"query": q} if q else {}),
              **({"kind": kind} if kind in ("credit-card", "debit-card") else {})}
    elif topic == "loans":
        a |= {"amount": amount or 1_000_000, "tenureMonths": tenure_months or 60, "limit": limit,
              **({"kind": kind} if kind in ("personal-loan", "housing-loan", "vehicle-loan") else {})}
    elif topic == "offers":
        a |= {"limit": limit, **({"query": q} if q else {})}
    elif topic == "branches":
        a |= {"limit": limit, **({"town": t} if t else {}), **({"name": q} if q else {})}
    elif topic == "bank_codes":
        a |= {"limit": limit, **({"branch": t or q} if (t or q) else {})}
    elif topic == "customer_care":
        a |= {"limit": 3}
    return a


@traceable(run_type="tool", name="bank_data_mcp")
async def our_bank_data(topic: str, **kw) -> dict:
    s = get_settings()
    if not s.bank_data_enabled:
        raise MCPError("bank product data source is switched off")
    if topic not in TOPICS:
        raise MCPError(f"unknown topic {topic!r}")
    if chaos.is_active("mcp"):
        raise MCPError("simulated MCP outage (chaos mode)")
    if breaker.open:
        raise MCPError("bank data circuit breaker open - temporarily unavailable")
    _check_url(s.bank_data_mcp_url)
    tool, args = TOPICS[topic], build_args(topic, **kw)
    try:
        res = await asyncio.wait_for(_call(tool, args), s.tool_timeout_seconds)
    except Exception as exc:
        breaker.failure()
        log.warning("bank_data.failure", tool=tool, error=repr(exc))
        raise MCPError(f"bank data call failed: {type(exc).__name__}") from exc
    breaker.success()
    if getattr(res, "isError", False):
        raise MCPError("bank data source returned an error")
    text = "".join(c.text for c in res.content if getattr(c, "type", "") == "text")[:MAX_RESULT_CHARS]
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        data = {"answer": text}
    data, dropped = scope_to_our_bank(data)
    if topic == "branches" and kw.get("town") and isinstance(data, dict) and isinstance(data.get("branches"), list):
        town = kw["town"].strip().lower()  # branches IN the town first (upstream also matches "Kandy Road")
        data["branches"].sort(key=lambda b: town not in str(b.get("address", "")).lower().rstrip(". ").split(",")[-1])
    if dropped:
        log.info("bank_data.scoped", tool=tool, dropped_other_banks=dropped)
    return {"bank": s.our_bank_name, "topic": topic, "source": "anybanq.lk (public data)", "data": data,
            "other_banks_removed": dropped}


# ---------------------------------------------------------------- routing without a language model
_AMOUNT = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(million|mn|m|lakh|lakhs|k)?\b", re.I)
_TENURE = re.compile(r"(\d{1,3})\s*(year|yr|month)s?", re.I)
_TOWN = re.compile(r"\b(?:in|near|at)\s+([A-Za-z][A-Za-z ]{2,30}?)(?:\?|\.|,|$| branch| atm)", re.I)


INTERNAL_SIGNALS = ("incident", "outage", "failing", "failed", "failure", "rejected", "root cause", "postmortem",
                    "policy", "policies", "runbook", "spec", "architecture", "reward", "points", "migration",
                    "employee", "staff", "on call", "on-call", "sev1", "sev2", "latency", "timeout", "retry",
                    "certificate", "batch", "settlement", "our system", "review board", "risk committee")


def detect_topic(question: str) -> tuple[str, dict] | None:
    """Keyword routing for the offline/heuristic path. None = not a bank product question."""
    q = question.lower()
    kw: dict = {}
    if any(k in q for k in INTERNAL_SIGNALS):  # incidents, policies, runbooks, our systems -> internal knowledge
        return None
    if any(k in q for k in ("swift code", "swift/bic", " bic", "bank code", "branch code", "sort code")):
        topic = "bank_codes"
    elif any(k in q for k in ("hotline", "customer care", "call centre", "call center", "lost card", "stolen card",
                              "contact number", "whatsapp")):
        topic = "customer_care"
    elif any(k in q for k in ("transfer fee", "transfer charge", "fund transfer fee")) or (
            "cefts" in q and any(k in q for k in ("fee", "charge", "cost"))):
        topic = "transfer_fees"
    elif any(k in q for k in ("offer", "discount", "promotion", "deal ")):
        topic = "offers"
        kw["query"] = next((w for w in ("dining", "hotel", "fashion", "supermarket", "travel", "electronics",
                                        "jewellery", "christmas", "online") if w in q), "")
    elif any(k in q for k in ("credit card", "debit card", "annual fee", "card fee", "joining fee")):
        topic = "cards"
        kw["kind"] = "debit-card" if "debit" in q else "credit-card"
    elif any(k in q for k in ("loan", "instalment", "installment", "emi ")):
        topic = "loans"
        kw["kind"] = ("housing-loan" if any(w in q for w in ("housing", "home", "house")) else
                      "vehicle-loan" if any(w in q for w in ("vehicle", "car ", "leasing")) else "personal-loan")
        if m := _AMOUNT.search(q.replace("rs.", "").replace("lkr", "")):
            n = float(m.group(1).replace(",", ""))
            n *= {"million": 1e6, "mn": 1e6, "m": 1e6, "lakh": 1e5, "lakhs": 1e5, "k": 1e3}.get((m.group(2) or "").lower(), 1)
            if n >= 10_000:
                kw["amount"] = n
        if m := _TENURE.search(q):
            kw["tenure_months"] = int(m.group(1)) * (12 if m.group(2).lower().startswith(("year", "yr")) else 1)
    elif any(k in q for k in ("fixed deposit", "fd rate", "savings account", "deposit rate", "our products",
                              "bank products")):
        topic = "products"
        kw["kind"] = "fixed-deposit" if ("fixed" in q or "fd" in q.split()) else (
            "savings-accounts" if "saving" in q else "")
    elif any(k in q for k in ("branch", " atm", "atms")):
        topic = "branches"
        if m := _TOWN.search(question):
            kw["town"] = m.group(1).strip()
    elif any(k in q for k in ("profit", "total assets", "financial results", "shareholder", "financial performance")):
        topic = "financials"
    else:
        return None
    return topic, {k: v for k, v in kw.items() if v}
