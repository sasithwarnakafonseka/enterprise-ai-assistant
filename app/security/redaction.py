"""Sensitive-data detection and redaction.

Used on: model output (output guard), structured logs, and LangSmith traces
(so the observability vendor never receives secrets or card numbers).
"""
from __future__ import annotations

import re

SECRET_PATTERNS = {
    "api_key": re.compile(r"\b(sk-[A-Za-z0-9_\-]{16,}|sk-ant-[A-Za-z0-9_\-]{16,}|pcsk_[A-Za-z0-9_]{16,}|lsv2_[A-Za-z0-9_]{16,})\b"),
    "aws_key": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    "private_key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "jwt": re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
    "password_assignment": re.compile(r"(?i)\b(password|passwd|pwd)\s*[:=]\s*\S+"),
}
PII_PATTERNS = {
    # Sri Lankan NIC: old (9 digits + V/X) and new (12 digits)
    "national_id": re.compile(r"\b(\d{9}[VvXx]|\d{12})\b"),
    "phone": re.compile(r"(?<!\d)(\+94|0)7\d[\s-]?\d{3}[\s-]?\d{4}\b"),
}
CARD_CANDIDATE = re.compile(r"\b(?:\d[ -]?){13,19}\b")


def _luhn(number: str) -> bool:
    digits = [int(d) for d in number if d.isdigit()]
    checksum = 0
    for i, d in enumerate(reversed(digits)):
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        checksum += d
    return len(digits) >= 13 and checksum % 10 == 0


def find_sensitive(text: str) -> list[str]:
    found = [name for name, rx in {**SECRET_PATTERNS, **PII_PATTERNS}.items() if rx.search(text)]
    if any(_luhn(m.group(0)) for m in CARD_CANDIDATE.finditer(text)):
        found.append("card_number")
    return found


def redact(text: str) -> str:
    if not isinstance(text, str):
        return text
    for name, rx in {**SECRET_PATTERNS, **PII_PATTERNS}.items():
        text = rx.sub(f"[REDACTED:{name}]", text)
    return CARD_CANDIDATE.sub(lambda m: "[REDACTED:card_number]" if _luhn(m.group(0)) else m.group(0), text)


def redact_obj(obj):
    """Recursive redaction for dicts/lists (log events, trace payloads)."""
    if isinstance(obj, str):
        return redact(obj)
    if isinstance(obj, dict):
        return {k: ("[REDACTED]" if k.lower() in {"password", "token", "authorization", "api_key"} else redact_obj(v))
                for k, v in obj.items()}
    if isinstance(obj, list):
        return [redact_obj(v) for v in obj]
    return obj


def structlog_redactor(_, __, event_dict):
    return redact_obj(event_dict)
