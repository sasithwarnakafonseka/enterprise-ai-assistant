"""Tool registry + secure executor.

The LLM can only *propose* a tool call. The executor decides, in code:
  1. RBAC         - is this role allowed to run this tool?  (rbac.py)
  2. validation   - strict pydantic schema, extra fields forbidden
  3. injection    - string arguments scanned for injection / abuse
  4. approval     - privileged tools require a human-in-the-loop decision
  5. isolation    - timeout per tool; code runs only in the sandbox
  6. audit        - every attempt (allowed or denied) is hash-chain logged

Plug-and-play: register a new tool with `@tool(...)`; agents discover it from
the registry and the permission table controls who may use it.
"""
from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from langsmith import traceable
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.core import chaos
from app.core.config import get_settings
from app.core.errors import (AssistantError, AuthorizationError, MCPError, SecurityViolation,
                             ToolTimeoutError, ToolValidationError)
from app.core.events import emit
from app.security import rbac
from app.security.audit import get_audit
from app.security.content_guard import scan


class StrictArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, str_max_length=500)


@dataclass
class ToolSpec:
    name: str
    description: str
    args_model: type[StrictArgs]
    handler: Callable[..., Awaitable]
    timeout: float
    requires_approval: bool = False


REGISTRY: dict[str, ToolSpec] = {}


def tool(name: str, description: str, args_model: type[StrictArgs], timeout: float | None = None):
    def deco(fn):
        REGISTRY[name] = ToolSpec(name, description, args_model, fn, timeout or get_settings().tool_timeout_seconds,
                                  requires_approval=name in rbac.APPROVAL_REQUIRED)
        return fn
    return deco


def tools_for_role(role: str) -> list[dict]:
    return [{"name": t.name, "description": t.description, "args": t.args_model.model_json_schema()["properties"]}
            for t in REGISTRY.values() if rbac.can_use_tool(role, t.name)]


@dataclass
class ToolOutcome:
    tool: str
    ok: bool
    result: object = None
    error: str | None = None
    status: str = "ok"  # ok | denied | invalid | timeout | unavailable | error | needs_approval
    duration_ms: int = 0

    def as_dict(self) -> dict:
        return self.__dict__.copy()


@traceable(run_type="tool", name="secure_tool_executor")
async def execute(name: str, args: dict, user: dict, *, approved: bool = False, context: dict | None = None) -> ToolOutcome:
    audit = get_audit()
    actor, role = user["user_id"], user["role"]
    started = time.perf_counter()
    spec = REGISTRY.get(name)

    def done(**kw) -> ToolOutcome:
        out = ToolOutcome(tool=name, duration_ms=int((time.perf_counter() - started) * 1000), **kw)
        emit("tool", f"{name}: {out.status}", tool=name, args=args, status=out.status,
             duration_ms=out.duration_ms, error=out.error)
        return out

    emit("tool", f"Tool call requested: {name}", tool=name, args=args, status="requested")
    try:
        if spec is None:
            raise ToolValidationError(f"unknown tool '{name}'")
        rbac.require_tool(role, name)
        try:
            parsed = spec.args_model.model_validate(args)
        except ValidationError as exc:
            raise ToolValidationError(f"invalid arguments: {exc.errors()[0]['msg']}") from exc
        for v in parsed.model_dump().values():
            if isinstance(v, str) and scan(v).suspicious:
                raise SecurityViolation("tool argument contains instruction-like or abusive content")
        if spec.requires_approval and not approved:
            await audit.record(actor, role, f"tool:{name}", "approval_requested", args=args)
            return done(ok=False, status="needs_approval", error="human approval required")
        if chaos.is_active("tool_timeout"):
            spec_timeout = 0.01
        else:
            spec_timeout = spec.timeout
        result = await asyncio.wait_for(spec.handler(parsed, user=user, context=context or {}), spec_timeout)
        await audit.record(actor, role, f"tool:{name}", "success", args=args)
        return done(ok=True, result=result)
    except AuthorizationError as exc:
        await audit.record(actor, role, f"tool:{name}", "denied", args=args, reason=str(exc))
        return done(ok=False, status="denied", error=str(exc))
    except (ToolValidationError, SecurityViolation) as exc:
        await audit.record(actor, role, f"tool:{name}", "rejected", args=args, reason=str(exc))
        return done(ok=False, status="invalid", error=str(exc))
    except (asyncio.TimeoutError, ToolTimeoutError):
        await audit.record(actor, role, f"tool:{name}", "timeout", args=args)
        why = " (simulated: the 'Tool timeouts' resilience demo switch is on)" if chaos.is_active("tool_timeout") else ""
        return done(ok=False, status="timeout", error=f"tool '{name}' timed out{why}")
    except MCPError as exc:
        return done(ok=False, status="unavailable", error=str(exc))
    except AssistantError as exc:
        return done(ok=False, status="error", error=str(exc))
    except Exception as exc:  # never leak stack traces to the model or the user
        await audit.record(actor, role, f"tool:{name}", "error", error=type(exc).__name__)
        return done(ok=False, status="error", error=f"internal tool error ({type(exc).__name__})")
