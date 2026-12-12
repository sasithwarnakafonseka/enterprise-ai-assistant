"""Knowledge access scope: WHAT knowledge an account may see.

Three independent dimensions, all enforced in the retrieval layer (and re-checked
by the validator on every citation), never only in the UI:

* clearance   - highest classification level: public < internal < confidential < restricted.
                Capped by the role's maximum (an admin can lower it for a person, never raise
                it above their role).
* departments - which departments' documents (e.g. payments, hr). Public documents
                stay visible to everyone in the bank. Empty = all departments.
* doc_types   - which kinds of knowledge (policy, runbook, incident, architecture,
                product_spec, meeting_notes, document). Empty = all types.

The scope is read from the account store on every request, so an administrator's
change applies to the very next question.
"""
from __future__ import annotations

from dataclasses import dataclass

from app.security.rbac import ACCESS_LEVELS, DATA_CLEARANCE, Role

DEPARTMENTS = ["cards", "digital", "executive", "general", "hr", "operations", "payments", "retail", "security",
               "technology", "treasury"]
DOC_TYPES = ["architecture", "document", "incident", "meeting_notes", "policy", "product_spec", "runbook"]


def role_max_level(role: Role | str) -> str:
    return DATA_CLEARANCE[Role(role)][-1]


@dataclass(frozen=True)
class KnowledgeScope:
    levels: tuple[str, ...]
    departments: tuple[str, ...] | None = None   # None = all
    doc_types: tuple[str, ...] | None = None     # None = all

    @property
    def clearance(self) -> str:
        return self.levels[-1] if self.levels else "none"

    def allows(self, meta: dict) -> bool:
        if meta.get("access_level") not in self.levels:
            return False
        if self.departments is not None and meta.get("access_level") != "public" \
                and meta.get("department") not in self.departments:
            return False
        if self.doc_types is not None and meta.get("document_type") not in self.doc_types:
            return False
        return True

    def metadata_filter(self) -> dict | None:
        """Vector-store filter for the department / type dimensions (levels are namespaces)."""
        parts = []
        if self.departments is not None:
            parts.append({"$or": [{"access_level": "public"}, {"department": {"$in": list(self.departments)}}]})
        if self.doc_types is not None:
            parts.append({"document_type": {"$in": list(self.doc_types)}})
        if not parts:
            return None
        return parts[0] if len(parts) == 1 else {"$and": parts}

    def as_dict(self) -> dict:
        return {"clearance": self.clearance, "levels": list(self.levels),
                "departments": list(self.departments) if self.departments is not None else "all",
                "doc_types": list(self.doc_types) if self.doc_types is not None else "all"}


def build_scope(role: Role | str, clearance: str | None = None, departments=None, doc_types=None) -> KnowledgeScope:
    allowed = DATA_CLEARANCE[Role(role)]
    if clearance in ACCESS_LEVELS:  # lower the ceiling, never raise it above the role
        allowed = [lvl for lvl in allowed if ACCESS_LEVELS.index(lvl) <= ACCESS_LEVELS.index(clearance)]
    deps = tuple(sorted(d for d in departments if d in DEPARTMENTS)) if departments else None
    types = tuple(sorted(t for t in doc_types if t in DOC_TYPES)) if doc_types else None
    return KnowledgeScope(tuple(allowed), deps, types)


def scope_for(subject) -> KnowledgeScope:
    """subject: a role (str/Role) -> the role's default scope; a user dict -> its stored scope."""
    if isinstance(subject, dict):
        sc = subject.get("scope") or {}
        deps = sc.get("departments")
        types = sc.get("doc_types")
        return build_scope(subject["role"], sc.get("clearance"),
                           None if deps in (None, "all") else deps, None if types in (None, "all") else types)
    return build_scope(subject)
