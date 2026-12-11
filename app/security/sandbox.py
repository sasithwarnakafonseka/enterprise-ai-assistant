"""Isolated execution of LLM-generated Python (RLM search plans, analysis tool).

Defence in depth:
1. AST allow-list: no imports, no dunder/private attribute access, no
   eval/exec/open/getattr..., no global/nonlocal, no class defs, no try/with.
2. Fresh interpreter process (`python -I -S`: isolated mode, no site, no user
   env vars) with an EMPTY environment, so no API keys are reachable.
3. rlimits: CPU seconds, address space, open files, zero file writes.
4. Wall-clock timeout; the process is killed on expiry.
5. Curated builtins only; only JSON crosses the process boundary, size-capped.

Swap point: `run_sandboxed` is the only entry point - it can be replaced by a
call to a separate sandbox service (gVisor / Firecracker) without touching callers.
"""
from __future__ import annotations

import ast
import asyncio
import json
import sys
import tempfile
from pathlib import Path

from app.core.errors import ToolTimeoutError, ToolValidationError

WORKER = Path(__file__).with_name("sandbox_worker.py")
FORBIDDEN_NAMES = {
    "eval", "exec", "compile", "open", "__import__", "globals", "locals", "vars", "getattr", "setattr",
    "delattr", "input", "breakpoint", "help", "exit", "quit", "memoryview", "type", "object", "super",
    "classmethod", "staticmethod", "property", "dir", "id", "hasattr",
}
FORBIDDEN_NODES = (ast.Import, ast.ImportFrom, ast.Global, ast.Nonlocal, ast.ClassDef, ast.AsyncFunctionDef,
                   ast.Await, ast.AsyncFor, ast.AsyncWith, ast.With, ast.Try, ast.Raise, ast.Delete)
MAX_CODE_CHARS = 6000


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


async def run_sandboxed(code: str, variables: dict, timeout: float = 10.0) -> dict:
    validate_code(code)
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-I", "-S", str(WORKER), stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE, env={}, cwd=tempfile.gettempdir())
    payload = json.dumps({"code": code, "variables": variables}, default=str).encode()
    try:
        out, err = await asyncio.wait_for(proc.communicate(payload), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise ToolTimeoutError(f"sandbox exceeded {timeout}s") from None
    if proc.returncode != 0 or not out:
        return {"ok": False, "error": f"sandbox process exited with code {proc.returncode} "
                                      f"(resource limit or crash)", "stdout": []}
    return json.loads(out)
