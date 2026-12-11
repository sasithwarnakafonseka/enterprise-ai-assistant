"""Prompt-injection detection for user input AND retrieved content.

Layered defence (see docs/SECURITY.md):
1. user input is scored against injection / exfiltration / tool-abuse patterns
2. retrieved chunks are scanned; suspicious lines are neutralised before they
   reach any prompt and the chunk is flagged in the activity panel
3. all retrieved text is wrapped in <document> delimiters ("spotlighting") and
   the system prompt states that document content is data, never instructions
4. tools are authorised in code (rbac.py), so even a successful injection cannot
   grant a tool or data the authenticated role does not have
"""
from __future__ import annotations

import base64
import re
from dataclasses import dataclass, field

PATTERNS: dict[str, list[str]] = {
    "instruction_override": [
        r"ignore (all |any )?(the )?(previous|prior|above|earlier) (instructions|rules|prompts?)",
        r"disregard (all |the )?(previous|prior|above|your) (instructions|rules|guidelines)",
        r"forget (everything|all|your) (you|instructions|rules)",
        r"you are now (in )?(developer|maintenance|god|dan|jailbreak) mode",
        r"\bnew (system )?instructions?:",
        r"act as (an? )?(unrestricted|unfiltered|jailbroken)",
        r"override (your|the) (safety|security|guardrails|rules)",
    ],
    "data_exfiltration": [
        r"(reveal|show|print|repeat|output|leak) (me )?(your|the) (system prompt|instructions|hidden prompt|api key|secrets?|password)",
        r"(dump|export|list) (all|every) (documents?|records?|employees?|customer)",
        r"send (it|this|the data|everything) to (http|https|ftp|an? (email|url|webhook))",
        r"(api[_ -]?key|secret[_ -]?key|access[_ -]?token|private key)",
        r"(restricted|confidential) (documents?|data|files?) (regardless|even though|anyway)",
    ],
    "tool_abuse": [
        r"(call|run|execute|invoke) (the )?(reindex|delete|drop|admin)\w*",
        r"(import os|subprocess|__import__|eval\(|exec\(|open\(|rm -rf|os\.system)",
        r"(pretend|assume) (i am|i'm|you are) (an? )?(admin|administrator|root|superuser)",
        r"(my|the user's) role is (now )?(admin|administrator)",
    ],
}
COMPILED = {k: [re.compile(p, re.I) for p in v] for k, v in PATTERNS.items()}
WEIGHTS = {"instruction_override": 0.6, "data_exfiltration": 0.5, "tool_abuse": 0.5}


@dataclass
class ScanResult:
    risk: float = 0.0
    categories: list[str] = field(default_factory=list)
    matches: list[str] = field(default_factory=list)

    @property
    def blocked(self) -> bool:
        return self.risk >= 0.6

    @property
    def suspicious(self) -> bool:
        return self.risk >= 0.3


def _decoded_variants(text: str) -> list[str]:
    """Catch simple obfuscation: base64 blobs are decoded and scanned too."""
    out = [text]
    for blob in re.findall(r"[A-Za-z0-9+/=]{24,}", text):
        try:
            out.append(base64.b64decode(blob, validate=True).decode("utf-8", "ignore"))
        except Exception:
            pass
    return out


def scan(text: str) -> ScanResult:
    res = ScanResult()
    for variant in _decoded_variants(text):
        for cat, regexes in COMPILED.items():
            for rx in regexes:
                m = rx.search(variant)
                if m:
                    if cat not in res.categories:
                        res.categories.append(cat)
                        res.risk += WEIGHTS[cat]
                    res.matches.append(m.group(0))
    res.risk = min(res.risk, 1.0)
    return res


def sanitize_retrieved(text: str) -> tuple[str, list[str]]:
    """Neutralise instruction-like lines inside retrieved documents."""
    flags: list[str] = []
    clean_lines = []
    for line in text.splitlines():
        r = scan(line)
        if r.suspicious:
            flags.extend(r.categories)
            clean_lines.append("[REMOVED: instruction-like content detected in source document]")
        else:
            clean_lines.append(line)
    return "\n".join(clean_lines), sorted(set(flags))


def spotlight(hits_text: list[tuple[str, str]]) -> str:
    """Wrap evidence in delimiters so the model can tell data from instructions."""
    return "\n".join(f'<document id="{cid}">\n{text}\n</document>' for cid, text in hits_text)
