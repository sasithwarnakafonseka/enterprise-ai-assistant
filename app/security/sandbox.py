"""Isolated execution of LLM-generated Python (RLM search plans, analysis tool).

Defence in depth:
1. AST allow-list: no imports, no dunder/private attribute access, no
   eval/exec/open/getattr..., no global/nonlocal, no async, no class defs.
2. Curated builtins only; helpers (Counter, statistics, math, date) injected.
3. Separate OS process (spawn) with CPU-time and memory rlimits and a
   wall-clock timeout; the process is killed on timeout.
4. Only JSON-serialisable `result` crosses the process boundary, size-capped.
"""
from __future__ import annotations

import ast
import asyncio
import json
import multiprocessing as mp

from app.core.errors import ToolTimeoutError, ToolValidationError

FORBIDDEN_NAMES = {
    "eval", "exec", "compile", "open", "__import__", "globals", "locals", "vars", "getattr", "setattr",
    "delattr", "input", "breakpoint", "help", "exit", "quit", "memoryview", "type", "object", "super",
    "classmethod", "staticmethod", "property", "dir", "id", "hasattr",
}
FORBIDDEN_NODES = (ast.Import, ast.ImportFrom, ast.Global, ast.Nonlocal, ast.ClassDef, ast.AsyncFunctionDef,
                   ast.Await, ast.AsyncFor, ast.AsyncWith, ast.With, ast.Try, ast.Raise, ast.Delete)
MAX_CODE_CHARS = 6000
MAX_RESULT_CHARS = 50_000


def validate_code(code: str) -> None:
    if len(code) > MAX_CODE_CHARS:
        raise ToolValidationError("generated code too long")
    try:
        tree = ast.parse(code, mode="exec")
    except SyntaxError as exc:
        raise ToolValidationError(f"syntax error in generated code: {exc}") from exc
    for node in ast.walk(tree):
        if isinstance(node, FORBIDDEN_NODES):
            raise ToolValidationError(f"forbidden construct: {type(node).__name__}")
        if isinstance(node, ast.Attribute) and node.attr.startswith("_"):
            raise ToolValidationError(f"access to private attribute '{node.attr}' is not allowed")
        if isinstance(node, ast.Name) and (node.id in FORBIDDEN_NAMES or node.id.startswith("__")):
            raise ToolValidationError(f"use of '{node.id}' is not allowed")
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and "__" in node.value:
            raise ToolValidationError("dunder strings are not allowed")


def _worker(code: str, variables_json: str, conn) -> None:  # runs in the child process
    try:
        import resource

        resource.setrlimit(resource.RLIMIT_CPU, (5, 5))
        resource.setrlimit(resource.RLIMIT_AS, (768 * 1024 * 1024, 768 * 1024 * 1024))
    except Exception:
        pass
    import math
    import statistics
    from collections import Counter, defaultdict
    from datetime import date, datetime, timedelta

    printed: list[str] = []
    safe_builtins = {n: __builtins__[n] if isinstance(__builtins__, dict) else getattr(__builtins__, n) for n in (
        "len", "range", "sorted", "sum", "min", "max", "enumerate", "zip", "dict", "list", "set", "tuple", "str",
        "int", "float", "bool", "round", "abs", "any", "all", "map", "filter", "isinstance", "reversed", "frozenset",
        "ValueError", "KeyError", "Exception")}
    safe_builtins["print"] = lambda *a: printed.append(" ".join(str(x) for x in a))
    env = {"__builtins__": safe_builtins, "Counter": Counter, "defaultdict": defaultdict, "statistics": statistics,
           "math": math, "date": date, "datetime": datetime, "timedelta": timedelta}
    env.update(json.loads(variables_json))
    try:
        exec(compile(code, "<sandbox>", "exec"), env)  # noqa: S102 - validated + isolated process
        result = env.get("result")
        payload = json.dumps({"ok": True, "result": result, "stdout": printed[-20:]}, default=str)
    except Exception as exc:  # report, never raise across the boundary
        payload = json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}", "stdout": printed[-20:]})
    conn.send(payload[:MAX_RESULT_CHARS])
    conn.close()


def _run(code: str, variables: dict, timeout: float) -> dict:
    ctx = mp.get_context("spawn")
    parent, child = ctx.Pipe(duplex=False)
    proc = ctx.Process(target=_worker, args=(code, json.dumps(variables, default=str), child), daemon=True)
    proc.start()
    child.close()
    try:
        if not parent.poll(timeout):
            raise ToolTimeoutError(f"sandbox exceeded {timeout}s")
        return json.loads(parent.recv())
    finally:
        if proc.is_alive():
            proc.kill()
        proc.join(1)


async def run_sandboxed(code: str, variables: dict, timeout: float = 10.0) -> dict:
    validate_code(code)
    return await asyncio.to_thread(_run, code, variables, timeout)
