"""Concrete tools. Importing this module registers them."""
from __future__ import annotations

from typing import Literal

from pydantic import Field

from app.retrieval.hybrid import get_retriever
from app.security.audit import get_audit
from app.security.sandbox import run_sandboxed
from app.tools.mcp_client import call_mcp_tool
from app.tools.registry import StrictArgs, tool

DOC_TYPES = Literal["incident", "policy", "architecture", "runbook", "product_spec", "meeting_notes"]


# ---------------------------------------------------------------- knowledge search
class KnowledgeSearchArgs(StrictArgs):
    query: str = Field(min_length=2, max_length=300)
    document_type: DOC_TYPES | None = None
    department: str | None = Field(None, max_length=40, pattern=r"^[a-z_]+$")
    created_after: str | None = Field(None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    top_k: int = Field(6, ge=1, le=15)


@tool("knowledge_search", "Hybrid (dense + BM25) search over indexed bank documents with metadata filters.",
      KnowledgeSearchArgs)
async def knowledge_search(args: KnowledgeSearchArgs, *, user: dict, context: dict):
    flt: dict = {}
    if args.document_type:
        flt["document_type"] = args.document_type
    if args.department:
        flt["department"] = args.department
    if args.created_after:
        flt["created_ts"] = {"$gte": int(args.created_after.replace("-", ""))}
    res = await get_retriever().search(args.query, user, filters=flt or None, top_k=args.top_k)
    return {"backend": res.backend, "degraded": res.degraded, "hits": [h.to_dict() for h in res.hits]}


# ---------------------------------------------------------------- python analysis
class PythonAnalysisArgs(StrictArgs):
    code: str = Field(min_length=5, max_length=6000)
    purpose: str = Field("", max_length=200)


@tool("python_analysis", "Run sandboxed Python over `records` (retrieved structured data). Set `result`.",
      PythonAnalysisArgs, timeout=15)
async def python_analysis(args: PythonAnalysisArgs, *, user: dict, context: dict):
    records = context.get("records", [])
    out = await run_sandboxed(args.code, {"records": records}, timeout=10)
    if not out.get("ok"):
        raise ValueError(out.get("error", "analysis failed"))
    return {"result": out["result"], "stdout": out.get("stdout", []), "records_analysed": len(records)}


# ---------------------------------------------------------------- MCP tools
class DirectoryArgs(StrictArgs):
    name: str = Field("", max_length=60)
    department: str = Field("", max_length=40)


class ServiceArgs(StrictArgs):
    service: str = Field("", max_length=60)


class IncidentArgs(StrictArgs):
    system: str = Field("", max_length=60)
    status: Literal["", "open", "closed", "monitoring"] = ""


@tool("employee_directory", "MCP: find employees, owners and on-call engineers.", DirectoryArgs)
async def employee_directory(args: DirectoryArgs, *, user: dict, context: dict):
    return await call_mcp_tool("employee_directory", args.model_dump())


@tool("service_catalog", "MCP: service ownership, tier, SLO, live status, dependencies.", ServiceArgs)
async def service_catalog(args: ServiceArgs, *, user: dict, context: dict):
    return await call_mcp_tool("service_catalog", args.model_dump())


class BankDataArgs(StrictArgs):
    topic: Literal["products", "cards", "loans", "offers", "branches", "customer_care", "bank_codes",
                   "transfer_fees", "financials"]
    query: str = Field("", max_length=120)
    town: str = Field("", max_length=60)
    kind: str = Field("", max_length=30)
    amount: float | None = Field(None, gt=0, le=1e10)
    tenure_months: int | None = Field(None, ge=1, le=480)


@tool("our_bank_products",
      "Public data about OUR bank only (Commercial Bank of Ceylon) from the AnybanQ MCP: products, cards, "
      "loan instalments, card offers, branches, customer care, bank codes, transfer fees, financials. "
      "Never returns other banks.", BankDataArgs)
async def our_bank_products(args: BankDataArgs, *, user: dict, context: dict):
    from app.tools.bank_data import our_bank_data

    return await our_bank_data(args.topic, query=args.query, town=args.town, kind=args.kind,
                               amount=args.amount, tenure_months=args.tenure_months)


@tool("incident_records", "MCP: live incident tracker records.", IncidentArgs)
async def incident_records(args: IncidentArgs, *, user: dict, context: dict):
    return await call_mcp_tool("incident_records", args.model_dump())


# ---------------------------------------------------------------- admin tools
class ListDocumentsArgs(StrictArgs):
    document_type: DOC_TYPES | None = None


@tool("list_documents", "List the documents the CURRENT USER may access (titles and metadata only, never content "
      "of documents outside their access).", ListDocumentsArgs)
async def list_documents(args: ListDocumentsArgs, *, user: dict, context: dict):
    from app.security.knowledge import scope_for

    docs = [d for d in get_retriever().catalog_for(user)
            if not args.document_type or d["document_type"] == args.document_type]
    keep = ("doc_id", "title", "document_type", "department", "access_level", "created_date")
    return {"scope": scope_for(user).as_dict(), "count": len(docs),
            "documents": sorted(({k: d.get(k) for k in keep} for d in docs),
                                key=lambda d: (d["document_type"] or "", d["doc_id"]))}


class ReindexArgs(StrictArgs):
    reason: str = Field(min_length=3, max_length=200)


@tool("reindex_documents", "ADMIN: rebuild the search index from the document store (requires approval).",
      ReindexArgs, timeout=600)
async def reindex_documents(args: ReindexArgs, *, user: dict, context: dict):
    from scripts.ingest import ingest

    summary = await ingest(local_only=False)
    get_retriever.cache_clear()
    return summary


class SyncNasArgs(StrictArgs):
    reason: str = Field(min_length=3, max_length=200)


@tool("sync_nas", "ADMIN: sync internal documents from the NAS share and re-index changes (requires approval).",
      SyncNasArgs, timeout=300)
async def sync_nas(args: SyncNasArgs, *, user: dict, context: dict):
    from scripts.sync_nas import run

    result = await run()
    get_retriever.cache_clear()
    return result


class AuditArgs(StrictArgs):
    limit: int = Field(20, ge=1, le=100)


@tool("view_audit_log", "ADMIN: show recent audit events and verify the tamper-evident hash chain.", AuditArgs)
async def view_audit_log(args: AuditArgs, *, user: dict, context: dict):
    audit = get_audit()
    return {"integrity": audit.verify(), "events": audit.tail(args.limit)}
