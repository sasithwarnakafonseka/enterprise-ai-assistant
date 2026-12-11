"""Request/response contracts (strict: unknown fields rejected, sizes bounded)."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class LoginRequest(Strict):
    username: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")
    password: str = Field(min_length=1, max_length=256)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: dict


class ChatRequest(Strict):
    message: str = Field(min_length=1, max_length=4000)
    session_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")


class ResumeRequest(Strict):
    session_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    approved: bool
    comment: str = Field("", max_length=500)


class FeedbackRequest(Strict):
    run_id: str = Field(min_length=8, max_length=64)
    session_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    score: Literal[-1, 1]
    comment: str = Field("", max_length=500)


class ChaosRequest(Strict):
    fault: Literal["vector_db", "llm", "mcp", "tool_timeout", "all"]
    enabled: bool
