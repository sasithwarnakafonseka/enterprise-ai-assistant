"""Role based access control: one table, enforced in code (never by the LLM).

Two dimensions are controlled:
* data   - which Pinecone namespaces (= access levels) a role may query
* tools  - which tools a role may execute

The agent receives the role from the authenticated token stored in graph state.
Nothing the user types (or a retrieved document says) can change it.
"""
from __future__ import annotations

from enum import Enum

from app.core.errors import AuthorizationError


class Role(str, Enum):
    VIEWER = "viewer"
    ANALYST = "analyst"
    ADMIN = "admin"


ACCESS_LEVELS = ["public", "internal", "confidential", "restricted"]

DATA_CLEARANCE: dict[Role, list[str]] = {
    Role.VIEWER: ["public", "internal"],
    Role.ANALYST: ["public", "internal", "confidential"],
    Role.ADMIN: ["public", "internal", "confidential", "restricted"],
}

TOOL_PERMISSIONS: dict[Role, set[str]] = {
    Role.VIEWER: {"knowledge_search", "list_documents", "our_bank_products"},
    Role.ANALYST: {"knowledge_search", "list_documents", "our_bank_products", "python_analysis", "employee_directory", "service_catalog", "incident_records"},
    Role.ADMIN: {
        "knowledge_search", "list_documents", "our_bank_products", "python_analysis", "employee_directory", "service_catalog",
        "incident_records", "reindex_documents", "view_audit_log", "sync_nas",
    },
}

# Tools that change state or expose sensitive operations: require human approval.
APPROVAL_REQUIRED = {"reindex_documents", "sync_nas"}


def allowed_namespaces(role: Role | str) -> list[str]:
    return DATA_CLEARANCE[Role(role)]


def can_use_tool(role: Role | str, tool: str) -> bool:
    return tool in TOOL_PERMISSIONS[Role(role)]


def require_tool(role: Role | str, tool: str) -> None:
    if not can_use_tool(role, tool):
        raise AuthorizationError(f"role '{Role(role).value}' may not execute tool '{tool}'")
