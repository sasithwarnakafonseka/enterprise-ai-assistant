"""Module version management.

    python scripts/module_versions.py list
    python scripts/module_versions.py check --base origin/main      # CI: changed modules must bump their version
    python scripts/module_versions.py changelog security 1.3.0     # used by release_module.sh
    python scripts/module_versions.py compat                       # declared cross-module requirements

A module = a package under app/ whose __init__.py defines __version__.
Its optional REQUIRES dict declares what it needs from other modules,
e.g. REQUIRES = {"security": ">=1.2.0"}.
"""
from __future__ import annotations

import argparse
import ast
import re
import subprocess
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core.versioning import compat_problems as _compat, parse_version  # noqa: E402

APP = ROOT / "app"
# files that never require a version bump on their own
IGNORED = ("CHANGELOG.md",)


def _module_meta(source: str) -> tuple[str | None, dict]:
    version, requires = None, {}
    for node in ast.parse(source).body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            name = node.targets[0].id
            if name == "__version__":
                version = ast.literal_eval(node.value)
            elif name == "REQUIRES":
                requires = ast.literal_eval(node.value)
    return version, requires


def modules() -> dict[str, dict]:
    out = {}
    for init in sorted(APP.glob("*/__init__.py")):
        version, requires = _module_meta(init.read_text())
        if version:
            out[init.parent.name] = {"version": version, "requires": requires}
    return out


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout


def version_at(ref: str, module: str) -> str | None:
    try:
        return _module_meta(_git("show", f"{ref}:app/{module}/__init__.py"))[0]
    except subprocess.CalledProcessError:
        return None  # module did not exist at that ref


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


def compat_problems(mods: dict[str, dict] | None = None) -> list[str]:
    mods = mods or modules()
    problems = []
    for name, meta in mods.items():
        for dep, spec in meta["requires"].items():
            if dep not in mods:
                problems.append(f"{name} requires missing module '{dep}'")
            elif not satisfies(mods[dep]["version"], spec):
                problems.append(f"{name} requires {dep} {spec}, found {mods[dep]['version']}")
    return problems


def check(base: str) -> int:
    changed_files = [f for f in _git("diff", "--name-only", f"{base}...HEAD").splitlines() if f.startswith("app/")]
    changed = sorted({f.split("/")[1] for f in changed_files
                      if len(f.split("/")) > 2 and not f.endswith(IGNORED)})
    mods = modules()
    errors = []
    for m in changed:
        if m not in mods:
            continue
        before, now = version_at(base, m), mods[m]["version"]
        if before is None:
            print(f"  new module  {m} {now}")
        elif parse_version(now) <= parse_version(before):
            errors.append(f"{m}: code changed but version is still {now} (was {before}) - "
                          f"run scripts/release_module.sh {m} <new version>")
        else:
            print(f"  bumped      {m} {before} -> {now}")
    errors += [f"compatibility: {p}" for p in compat_problems(mods)]
    for e in errors:
        print(f"  ERROR       {e}")
    print("module versions OK" if not errors else f"{len(errors)} problem(s)")
    return 1 if errors else 0


def changelog(module: str, version: str) -> None:
    """Prepend a section listing the commits that touched the module since its last release tag."""
    tags = [t for t in _git("tag", "--list", f"{module}/v*", "--sort=-v:refname").splitlines() if t]
    rng = [f"{tags[0]}..HEAD"] if tags else []
    subjects = _git("log", "--format=%s", *rng, "--", f"app/{module}").splitlines()
    subjects = [s for s in subjects if not s.startswith("release(")] or ["maintenance release"]
    path = APP / module / "CHANGELOG.md"
    old = path.read_text() if path.exists() else f"# {module} changelog\n"
    head, _, rest = old.partition("\n")
    entry = f"\n## {version} ({date.today().isoformat()})\n\n" + "\n".join(f"- {s}" for s in subjects) + "\n"
    path.write_text(head + "\n" + entry + rest)
    print(f"updated {path.relative_to(ROOT)}")


README = ROOT / "README.md"
START, END = "<!-- MODULE_VERSIONS:START -->", "<!-- MODULE_VERSIONS:END -->"


def _last_release(module: str) -> str:
    cl = APP / module / "CHANGELOG.md"
    if cl.exists():
        m = re.search(r"^## [\d.]+ \((\d{4}-\d{2}-\d{2})\)", cl.read_text(), re.M)
        if m:
            return m.group(1)
    return "-"


def _test_count() -> str:
    out = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q"], cwd=ROOT,
                         capture_output=True, text=True).stdout
    m = re.search(r"(\d+) tests? collected", out)
    return m.group(1) if m else "?"


def readme_block() -> str:
    rows = ["| Module | Version | Last release | Requires |", "|---|---|---|---|"]
    for name, meta in modules().items():
        req = ", ".join(f"{k} {v}" for k, v in meta["requires"].items()) or "-"
        rows.append(f"| `{name}` | **{meta['version']}** | {_last_release(name)} | {req} |")
    return (f"{START}\n_Generated by `make versions` - do not edit by hand._\n\n" + "\n".join(rows)
            + f"\n\n**Tests:** {_test_count()} automated tests, fully offline (`make test`).\n{END}")


def readme(check_only: bool = False) -> int:
    text = README.read_text()
    if START not in text:
        print("README has no module version block")
        return 1
    new = re.sub(re.escape(START) + r".*?" + re.escape(END), lambda _: readme_block(), text, flags=re.S)
    if new == text:
        print("README module versions up to date")
        return 0
    if check_only:
        print("README module versions are out of date - run `make versions`")
        return 1
    README.write_text(new)
    print("README module versions updated")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    sub.add_parser("compat")
    c = sub.add_parser("check")
    c.add_argument("--base", default="origin/main")
    rd = sub.add_parser("readme")
    rd.add_argument("--check", action="store_true")
    cl = sub.add_parser("changelog")
    cl.add_argument("module")
    cl.add_argument("version")
    a = ap.parse_args()
    if a.cmd == "list":
        for name, meta in modules().items():
            req = ", ".join(f"{k} {v}" for k, v in meta["requires"].items())
            print(f"{name:12} {meta['version']:8} {('requires ' + req) if req else ''}")
        return 0
    if a.cmd == "compat":
        problems = compat_problems()
        print("\n".join(problems) or "all module requirements satisfied")
        return 1 if problems else 0
    if a.cmd == "readme":
        return readme(a.check)
    if a.cmd == "check":
        return check(a.base)
    changelog(a.module, a.version)
    return 0


if __name__ == "__main__":
    sys.exit(main())
