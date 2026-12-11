"""Sandbox worker - runs in a fresh, isolated interpreter (`python -I -S`).

Reads {"code", "variables"} JSON on stdin, writes {"ok", "result"|"error", "stdout"} on stdout.
Never imported by the application process.
"""
from __future__ import annotations

import json
import sys


def main() -> None:
    try:
        import resource

        resource.setrlimit(resource.RLIMIT_CPU, (5, 5))                      # CPU seconds
        resource.setrlimit(resource.RLIMIT_AS, (512 * 1024 ** 2, 512 * 1024 ** 2))  # memory
        resource.setrlimit(resource.RLIMIT_NOFILE, (16, 16))                  # no fd exhaustion
        resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))                     # cannot write files
    except Exception:
        pass
    import builtins
    import math
    import statistics
    from collections import Counter, defaultdict
    from datetime import date, datetime, timedelta

    payload = json.loads(sys.stdin.read())
    printed: list[str] = []
    allowed = ("len", "range", "sorted", "sum", "min", "max", "enumerate", "zip", "dict", "list", "set", "tuple",
               "str", "int", "float", "bool", "round", "abs", "any", "all", "map", "filter", "isinstance", "reversed",
               "frozenset", "ValueError", "KeyError", "Exception")
    safe = {n: getattr(builtins, n) for n in allowed}
    safe["print"] = lambda *a: printed.append(" ".join(str(x) for x in a)[:500])
    env = {"__builtins__": safe, "Counter": Counter, "defaultdict": defaultdict, "statistics": statistics,
           "math": math, "date": date, "datetime": datetime, "timedelta": timedelta, **payload["variables"]}
    try:
        exec(compile(payload["code"], "<sandbox>", "exec"), env)  # noqa: S102 - AST-validated, isolated process
        out = {"ok": True, "result": env.get("result"), "stdout": printed[-20:]}
    except Exception as exc:
        out = {"ok": False, "error": f"{type(exc).__name__}: {exc}", "stdout": printed[-20:]}
    sys.stdout.write(json.dumps(out, default=str)[:50_000])


if __name__ == "__main__":
    main()
