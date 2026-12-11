"""Fault injection switches used to *demonstrate* graceful degradation.

An administrator can enable a fault (POST /admin/chaos) and the next turns will
exercise the fallback paths: vector_db -> local index, llm -> fallback/extractive,
mcp -> partial answer, tool_timeout -> timeout handling.
"""
from __future__ import annotations

FAULTS = {"vector_db", "llm", "mcp", "tool_timeout"}
_active: set[str] = set()


def enable(fault: str) -> None:
    if fault not in FAULTS:
        raise ValueError(f"unknown fault {fault!r}; choose from {sorted(FAULTS)}")
    _active.add(fault)


def disable(fault: str | None = None) -> None:
    if fault is None:
        _active.clear()
    else:
        _active.discard(fault)


def is_active(fault: str) -> bool:
    return fault in _active


def active() -> list[str]:
    return sorted(_active)
