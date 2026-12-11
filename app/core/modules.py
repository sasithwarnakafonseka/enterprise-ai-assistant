"""Runtime module registry: versions + declared cross-module requirements.

The API checks the requirements at start-up and refuses to start with an
incompatible combination (e.g. agents built for security>=1.2 deployed next to
security 1.1), and /health reports the result.
"""
from __future__ import annotations

import importlib

MODULES = ["core", "security", "retrieval", "ingestion", "memory", "llm", "mcp_server", "tools", "agents", "api"]


def registry() -> dict[str, dict]:
    out = {}
    for name in MODULES:
        mod = importlib.import_module(f"app.{name}")
        out[name] = {"version": mod.__version__, "requires": getattr(mod, "REQUIRES", {})}
    return out


def check_compatibility() -> list[str]:
    from app.core.versioning import compat_problems

    return compat_problems(registry())
