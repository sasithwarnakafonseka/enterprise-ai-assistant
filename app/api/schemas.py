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


class AccountCreate(Strict):
    username: str = Field(min_length=3, max_length=32, pattern=r"^[a-z0-9._-]+$")
    name: str = Field(min_length=2, max_length=80)
    role: Literal["viewer", "analyst", "admin"]
    department: str = Field(min_length=2, max_length=40, pattern=r"^[A-Za-z0-9 _-]+$")


class AccountUpdate(Strict):
    name: str | None = Field(None, min_length=2, max_length=80)
    role: Literal["viewer", "analyst", "admin"] | None = None
    department: str | None = Field(None, min_length=2, max_length=40, pattern=r"^[A-Za-z0-9 _-]+$")
    disabled: bool | None = None
    # knowledge access: clearance "max" = role maximum; [] = all departments / all types
    clearance: Literal["max", "public", "internal", "confidential", "restricted"] | None = None
    departments: list[str] | None = Field(None, max_length=20)
    doc_types: list[str] | None = Field(None, max_length=20)


class PasswordChange(Strict):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=12, max_length=256)


class ChaosRequest(Strict):
    fault: Literal["vector_db", "llm", "mcp", "tool_timeout", "all"]
    enabled: bool
