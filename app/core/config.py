"""Central, typed configuration loaded from environment / .env."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import secrets

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    # LLM
    llm_provider: str = "anthropic"
    anthropic_api_key: str = ""
    openai_api_key: str = ""
    llm_model_primary: str = "claude-sonnet-5-5"
    llm_model_fast: str = "claude-haiku-5-5"
    llm_fallback_model: str = "gpt-4o-mini"
    llm_timeout_seconds: float = 60.0
    # on-premises / self-hosted (OpenAI-compatible: vLLM, Ollama, LM Studio, TGI)
    onprem_base_url: str = ""
    onprem_api_key: str = ""
    onprem_model_primary: str = "llama3.1:70b"
    onprem_model_fast: str = "llama3.1:8b"
    onprem_embedding_model: str = "nomic-embed-text"
    onprem_embedding_dim: int = 768

    # Retrieval
    embedding_provider: str = "pinecone"
    vector_backend: str = "pinecone"
    pinecone_api_key: str = ""
    pinecone_index: str = "bank-knowledge"
    pinecone_cloud: str = "aws"
    pinecone_region: str = "us-east-1"
    hybrid_alpha: float = Field(0.6, ge=0.0, le=1.0)
    rerank_enabled: bool = True
    top_k: int = 8

    # Observability
    langsmith_tracing: bool = False
    langsmith_api_key: str = ""
    langsmith_project: str = "enterprise-ai-assistant"

    # Security
    redis_url: str = ""  # e.g. redis://:password@redis:6379/0 ; empty = in-process stores
    auth_mode: str = "session"  # session (server-side) | jwt
    jwt_secret: str = "change-me-in-production"
    jwt_ttl_minutes: int = 480
    brand_name: str = "Serendib Commercial Bank"
    rate_limit_viewer: str = "10,0.1"
    rate_limit_analyst: str = "20,0.2"
    rate_limit_admin: str = "50,0.5"
    max_input_chars: int = 4000

    # MCP / tools
    mcp_transport: str = "stdio"
    mcp_http_url: str = "http://localhost:8001/mcp"
    mcp_service_token: str = ""
    tool_timeout_seconds: float = 20.0

    # RLM
    rlm_batch_size: int = 4
    rlm_max_depth: int = 2
    rlm_max_docs: int = 40

    # Paths
    documents_dir: Path = ROOT / "data" / "documents"
    nas_cache_dir: Path = ROOT / "data" / "nas_documents"

    # NAS document source: a mounted share (NAS_PATH) or direct SMB 3 (NAS_SMB_*)
    nas_path: str = ""
    nas_smb_server: str = ""
    nas_smb_share: str = ""
    nas_smb_base_path: str = ""
    nas_smb_username: str = ""
    nas_smb_password: str = ""
    nas_smb_port: int = 445
    index_dir: Path = ROOT / "data" / "index"
    sqlite_path: Path = ROOT / "data" / "assistant.db"

    api_url: str = "http://localhost:8000"
    log_level: str = "INFO"

    environment: str = "development"

    @model_validator(mode="after")
    def _secure_defaults(self) -> "Settings":
        # Never run with a weak/default signing key: refuse in production,
        # generate an ephemeral random key in development.
        if self.jwt_secret in ("", "change-me-in-production") or len(self.jwt_secret) < 32:
            if self.environment == "production":
                raise ValueError("JWT_SECRET must be set to >= 32 random characters in production")
            self.jwt_secret = secrets.token_urlsafe(48)
        return self

    def corpus_dirs(self) -> list[Path]:
        return [d for d in (self.documents_dir, self.nas_cache_dir) if d.exists()]

    def bucket(self, role: str) -> tuple[float, float]:
        raw = getattr(self, f"rate_limit_{role}", "10,0.1")
        cap, refill = raw.split(",")
        return float(cap), float(refill)


@lru_cache
def get_settings() -> Settings:
    return Settings()
