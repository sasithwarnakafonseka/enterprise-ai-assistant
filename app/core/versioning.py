"""Semantic-version helpers shared by the runtime check and the release tooling (no app imports)."""
from __future__ import annotations

import re

SEMVER = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")


def parse_version(v: str) -> tuple[int, int, int]:
    m = SEMVER.match(v.strip())
    if not m:
        raise ValueError(f"not a semantic version: {v!r}")
    return tuple(int(x) for x in m.groups())  # type: ignore[return-value]


def satisfies(version: str, spec: str) -> bool:
    """spec: comma-separated constraints, e.g. '>=1.2.0,<2.0.0' or '==1.0.0'."""
    v = parse_version(version)
    for part in [p.strip() for p in spec.split(",") if p.strip()]:
        m = re.match(r"^(>=|<=|==|>|<)\s*(\S+)$", part)
        if not m:
            raise ValueError(f"bad constraint {part!r}")
        op, target = m.group(1), parse_version(m.group(2))
        ok = {">=": v >= target, "<=": v <= target, "==": v == target, ">": v > target, "<": v < target}[op]
        if not ok:
            return False
    return True


def compat_problems(mods: dict[str, dict]) -> list[str]:
    problems = []
    for name, meta in mods.items():
        for dep, spec in meta["requires"].items():
            if dep not in mods:
                problems.append(f"{name} requires missing module '{dep}'")
            elif not satisfies(mods[dep]["version"], spec):
                problems.append(f"{name} requires {dep} {spec}, found {mods[dep]['version']}")
    return problems
