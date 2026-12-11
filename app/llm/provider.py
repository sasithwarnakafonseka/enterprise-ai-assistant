"""LLM gateway: one interface, pluggable providers, layered fallbacks.

Every call names a `task` (used for LangSmith run names) and supplies a
deterministic `heuristic`. Resolution order for each call:

    primary model  ->  cross-provider fallback model  ->  heuristic (degraded)

So an LLM outage degrades answer quality but never crashes the turn, and the
`fake` provider (heuristics only) runs the full graph offline for tests/CI.

Model tiering (see docs/MODEL_SELECTION.md):
* primary (Claude Sonnet): routing, research planning, final answer
* fast    (Claude Haiku):  RLM batch analysis (map step), memory extraction
"""
from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from functools import lru_cache
from typing import TypeVar

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from pydantic import BaseModel

from app.core import chaos
from app.core.config import get_settings
from app.core.errors import LLMError
from app.core.events import emit
from app.core.logging import get_logger

log = get_logger(__name__)
T = TypeVar("T", bound=BaseModel)


class LLMGateway:
    def __init__(self):
        self.s = get_settings()
        self.provider = self.s.llm_provider
        self._models: dict[str, BaseChatModel | None] = {}

    # ------------------------------------------------------------ providers
    def _build(self, tier: str) -> BaseChatModel | None:
        builder = PROVIDERS.get(self.provider)
        return builder(self.s, tier) if builder else None

    def _fallback(self) -> BaseChatModel | None:
        s = self.s
        if self.provider != "openai" and s.openai_api_key:
            from langchain_openai import ChatOpenAI

            return ChatOpenAI(model=s.llm_fallback_model, api_key=s.openai_api_key, timeout=s.llm_timeout_seconds,
                              max_retries=1, temperature=0)
        return None

    def model(self, tier: str = "primary") -> BaseChatModel | None:
        if tier not in self._models:
            self._models[tier] = self._build(tier)
        return self._models[tier]

    def _candidates(self, tier: str) -> list[tuple[str, BaseChatModel]]:
        out = []
        if (m := self.model(tier)) is not None:
            out.append((f"{self.provider}:{tier}", m))
        if (fb := self._fallback()) is not None:
            out.append(("fallback", fb))
        return out

    def _check_chaos(self, label: str) -> None:
        if chaos.is_active("llm") and label != "fallback":
            raise LLMError("simulated LLM outage (chaos mode)")

    def _degraded(self, task: str, errors: list[str]) -> None:
        if self.provider != "fake":
            emit("error", f"LLM unavailable for '{task}'; using deterministic fallback", errors=errors)

    # ------------------------------------------------------------ calls
    async def structured(self, task: str, messages: list[BaseMessage], schema: type[T],
                         heuristic: Callable[[], T], tier: str = "primary") -> tuple[T, str]:
        errors = []
        for label, m in self._candidates(tier):
            try:
                self._check_chaos(label)
                out = await m.with_structured_output(schema).ainvoke(messages, config={"run_name": task})
                if isinstance(out, schema):
                    return out, label
                return schema.model_validate(out), label
            except Exception as exc:
                errors.append(f"{label}: {exc}")
                log.warning("llm.failure", task=task, model=label, error=str(exc))
        self._degraded(task, errors)
        return heuristic(), "heuristic"

    async def generate(self, task: str, messages: list[BaseMessage], heuristic: Callable[[], str],
                       tier: str = "primary") -> tuple[str, str]:
        errors = []
        for label, m in self._candidates(tier):
            try:
                self._check_chaos(label)
                res: AIMessage = await m.ainvoke(messages, config={"run_name": task})
                return _text(res), label
            except Exception as exc:
                errors.append(f"{label}: {exc}")
                log.warning("llm.failure", task=task, model=label, error=str(exc))
        self._degraded(task, errors)
        return heuristic(), "heuristic"

    async def stream(self, task: str, messages: list[BaseMessage], heuristic: Callable[[], str],
                     tier: str = "primary") -> AsyncIterator[tuple[str, str]]:
        """Yield (chunk, model_label). Falls back mid-stream only if nothing was sent yet."""
        errors = []
        for label, m in self._candidates(tier):
            sent = False
            try:
                self._check_chaos(label)
                async for chunk in m.astream(messages, config={"run_name": task}):
                    piece = _text(chunk)
                    if piece:
                        sent = True
                        yield piece, label
                return
            except Exception as exc:
                errors.append(f"{label}: {exc}")
                log.warning("llm.stream_failure", task=task, model=label, error=str(exc))
                if sent:
                    yield "\n\n_[response interrupted by a model error]_", label
                    return
        self._degraded(task, errors)
        text = heuristic()
        for i in range(0, len(text), 24):  # simulate streaming for a consistent UX
            yield text[i:i + 24], "heuristic"


# ---------------------------------------------------------------- provider registry
# Plug-and-play: add a provider by registering a builder; nothing else changes.
def _anthropic(s, tier):
    if not s.anthropic_api_key:
        return None
    from langchain_anthropic import ChatAnthropic

    name = s.llm_model_primary if tier == "primary" else s.llm_model_fast
    return ChatAnthropic(model=name, api_key=s.anthropic_api_key, timeout=s.llm_timeout_seconds,
                         max_retries=2, temperature=0, max_tokens=2048)


def _openai(s, tier):
    if not s.openai_api_key:
        return None
    from langchain_openai import ChatOpenAI

    return ChatOpenAI(model=s.llm_fallback_model, api_key=s.openai_api_key, timeout=s.llm_timeout_seconds,
                      max_retries=2, temperature=0)


def _on_prem(s, tier):
    """Self-hosted models behind an OpenAI-compatible endpoint (vLLM, Ollama, LM Studio, TGI).

    Data never leaves the bank's network: set LLM_PROVIDER=onprem and
    ONPREM_BASE_URL=http://gpu-node:8000/v1 (vLLM) or http://ollama:11434/v1.
    """
    if not s.onprem_base_url:
        return None
    from langchain_openai import ChatOpenAI

    name = s.onprem_model_primary if tier == "primary" else s.onprem_model_fast
    return ChatOpenAI(model=name, base_url=s.onprem_base_url, api_key=s.onprem_api_key or "not-needed",
                      timeout=s.llm_timeout_seconds, max_retries=2, temperature=0)


PROVIDERS: dict[str, Callable] = {"anthropic": _anthropic, "openai": _openai, "onprem": _on_prem}


def _text(msg) -> str:
    content = getattr(msg, "content", msg)
    if isinstance(content, str):
        return content
    if isinstance(content, list):  # anthropic content blocks
        return "".join(b.get("text", "") if isinstance(b, dict) else str(b) for b in content)
    return str(content)


@lru_cache
def get_llm() -> LLMGateway:
    return LLMGateway()
