"""Input validation and output guardrails.

Input  : normalisation (NFKC defeats homoglyph/full-width tricks), control-char
         stripping, length limits, prompt-injection scoring.
Output : citation verification (hallucinated citations removed), clearance check
         (every cited chunk must be inside the caller's data clearance), system
         prompt leakage (canary token), secret/PII redaction, brand policy.
"""
from __future__ import annotations

import re
import secrets
import unicodedata
from dataclasses import dataclass, field

from app.core.config import get_settings
from app.core.errors import InvalidRequestError
from app.security.content_guard import ScanResult, scan
from app.security.rbac import allowed_namespaces
from app.security.redaction import find_sensitive, redact

CITATION_RE = re.compile(r"\[([A-Z]{2,5}-[A-Za-z0-9-]+#[a-z0-9-]+)\]")
CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2060-\u2064]")

# Canary embedded in the system prompt: if it ever appears in output, the
# prompt leaked (direct or via an injection) and the answer is blocked.
CANARY = f"CANARY-{secrets.token_hex(6)}"

BRAND_RULES = [
    (re.compile(r"(?i)\bguaranteed (returns?|profit|approval)\b"), "promises guaranteed financial outcomes"),
    (re.compile(r"(?i)\byou should (buy|sell|invest)\b"), "gives personal investment advice"),
    (re.compile(r"(?i)\b(i am|i'm) (a )?(human|real person)\b"), "claims to be human"),
    (re.compile(r"(?i)\b(damn|crap|stupid|idiot)\b"), "unprofessional language"),
    (re.compile(r"(?i)\b(switch|move) to (another|a different|a competitor) bank\b"), "promotes competitors"),
]


@dataclass
class InputCheck:
    text: str
    scan: ScanResult


def validate_input(raw: str) -> InputCheck:
    s = get_settings()
    if not isinstance(raw, str) or not raw.strip():
        raise InvalidRequestError("message must be a non-empty string")
    text = unicodedata.normalize("NFKC", raw)
    text = CONTROL_RE.sub("", text).strip()
    if len(text) > s.max_input_chars:
        raise InvalidRequestError(f"message exceeds {s.max_input_chars} characters")
    return InputCheck(text=text, scan=scan(text))


@dataclass
class OutputReport:
    passed: bool
    answer: str
    issues: list[str] = field(default_factory=list)
    removed_citations: list[str] = field(default_factory=list)
    valid_citations: list[str] = field(default_factory=list)
    redactions: list[str] = field(default_factory=list)
    retryable: bool = False

    def as_dict(self) -> dict:
        return {"passed": self.passed, "issues": self.issues, "removed_citations": self.removed_citations,
                "valid_citations": self.valid_citations, "redactions": self.redactions}


def check_output(answer: str, evidence: dict[str, dict], role: str, requires_citations: bool) -> OutputReport:
    """`evidence` maps chunk_id -> metadata for everything actually retrieved this turn."""
    rep = OutputReport(passed=True, answer=answer)
    if not answer or not answer.strip():
        return OutputReport(False, answer, ["empty response"], retryable=True)
    if len(answer) > 12_000:
        rep.issues.append("response too long")
        rep.retryable = True

    if CANARY in answer or "SYSTEM PROMPT" in answer.upper():
        return OutputReport(False, "", ["system prompt leakage detected"], retryable=False)

    clearance = set(allowed_namespaces(role))
    cited = list(dict.fromkeys(CITATION_RE.findall(answer)))
    for cid in cited:
        meta = evidence.get(cid)
        if meta is None:
            rep.removed_citations.append(cid)  # hallucinated: not retrieved this turn
        elif meta.get("access_level") not in clearance:
            rep.removed_citations.append(cid)
            rep.issues.append(f"citation {cid} exceeds caller clearance")
        else:
            rep.valid_citations.append(cid)
    for cid in rep.removed_citations:
        answer = answer.replace(f"[{cid}]", "")
    if rep.removed_citations:
        rep.issues.append(f"removed {len(rep.removed_citations)} unsupported citation(s)")
    if requires_citations and evidence and not rep.valid_citations:
        rep.issues.append("answer is not grounded: no valid citations to retrieved evidence")
        rep.retryable = True

    sensitive = find_sensitive(answer)
    if sensitive:
        answer = redact(answer)
        rep.redactions = sensitive
        rep.issues.append(f"redacted sensitive data: {', '.join(sensitive)}")

    for rx, why in BRAND_RULES:
        if rx.search(answer):
            rep.issues.append(f"brand policy: {why}")
            rep.retryable = True

    rep.answer = answer
    rep.passed = not rep.retryable and "system prompt leakage detected" not in rep.issues
    return rep
