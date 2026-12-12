"""Central, typed configuration loaded from environment / .env."""
from __future__ import annotations

from functools import lru_cache
from typing import Literal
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
    # below this best rerank score the search returns nothing, so the assistant says it could not find an answer
    # instead of stitching unrelated sources together (calibrated with `make eval`; 0 disables)
    pinecone_candidates: int = 12  # results fetched per access level before Pinecone's reranker
    min_relevance_local: float = 0.30
    lexical_relative_floor: float = 0.6  # offline reranker: keep sections scoring >= 60% of the best one
    min_relevance_pinecone: float = 0.02  # bge-reranker-v2-m3: relevant ~0.9+, unrelated <0.05 (measured)

    # Observability
    langsmith_tracing: bool = False
    langsmith_api_key: str = ""
    langsmith_project: str = "enterprise-ai-assistant"
    langsmith_endpoint: str = "https://api.smith.langchain.com"  # EU accounts: https://eu.api.smith.langchain.com

    # Security
    redis_url: str = ""  # e.g. redis://:password@redis:6379/0 ; empty = in-process stores
    auth_mode: str = "session"  # session (server-side) | jwt
    jwt_secret: str = "change-me-in-production"
    jwt_ttl_minutes: int = 480
    brand_name: str = "Serendib Commercial Bank"
    internal_email_domains: str = "serendib.example"  # staff addresses kept; every other email is redacted
    rate_limit_viewer: str = "10,0.1"
    rate_limit_analyst: str = "20,0.2"
    rate_limit_admin: str = "50,0.5"
    max_input_chars: int = 4000

    # Our bank's public product data (AnybanQ MCP). Scoped in code to OUR bank only.
    bank_data_enabled: bool = True
    bank_data_mcp_url: str = "https://anybanq.lk/api/mcp"
    bank_data_allowed_hosts: str = "anybanq.lk"
    our_bank_name: str = "Commercial Bank Of Ceylon PLC"
    our_bank_aliases: str = "Commercial Bank,Commercial Bank of Ceylon,ComBank"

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
    local_cache_dir: Path = ROOT / "data" / "local_documents"  # parsed files from DOCUMENTS_DIR level folders

    # Where the knowledge documents come from - one switch, plug and play:
    #   local  - files in DOCUMENTS_DIR on this machine (default; nothing else needed)
    #   folder - a mounted NAS share or any folder (NAS_PATH), synced into the cache
    #   smb    - NAS over SMB 3 with encryption (NAS_SMB_*), synced into the cache
    #   s3     - an S3 bucket (S3_*; AWS or a local S3 server), synced into the cache
    document_source: Literal["local", "folder", "smb", "s3"] = "local"

    # NAS document source: a mounted share (NAS_PATH) or direct SMB 3 (NAS_SMB_*)
    nas_path: str = ""
    nas_smb_server: str = ""
    nas_smb_share: str = ""
    nas_smb_base_path: str = ""
    nas_smb_username: str = ""
    nas_smb_password: str = ""
    nas_smb_port: int = 445

    # S3 / S3-compatible document source (AWS S3 in production, MinIO locally)
    s3_bucket: str = ""
    s3_prefix: str = ""
    s3_endpoint_url: str = ""   # empty = AWS; http://127.0.0.1:9000 = local MinIO
    s3_region: str = "ap-south-1"
    s3_access_key_id: str = ""  # empty = default AWS credential chain (IAM role, profile)
    s3_secret_access_key: str = ""
    index_dir: Path = ROOT / "data" / "index"
    sqlite_path: Path = ROOT / "data" / "assistant.db"

    api_url: str = "http://localhost:8000"
    log_level: str = "INFO"

    environment: str = "development"  # development | production
    checkpointer: str = "memory"       # memory (dev) | sqlite (durable agent state; production default)
    cors_origins: str = "http://localhost:8501,http://ui:8501"
    demo_viewer_password: str = ""
    demo_analyst_password: str = ""
    demo_admin_password: str = ""

    @property
    def is_production(self) -> bool:
        return self.environment == "production"

    def production_problems(self) -> list[str]:
        """Everything that must be true before the API may start in production."""
        p = []
        if len(self.jwt_secret) < 32 or self.jwt_secret == "change-me-in-production":
            p.append("JWT_SECRET must be >= 32 random characters")
        if self.llm_provider == "fake":
            p.append("LLM_PROVIDER=fake is for development only")
        if not self.redis_url:
            p.append("REDIS_URL is required (shared sessions and global rate limits)")
        if self.mcp_transport == "http" and len(self.mcp_service_token) < 24:
            p.append("MCP_SERVICE_TOKEN must be >= 24 random characters")
        for role in ("viewer", "analyst", "admin"):
            pw = getattr(self, f"demo_{role}_password")
            if len(pw) < 12 or pw == f"{role}123":
                p.append(f"DEMO_{role.upper()}_PASSWORD must be set to >= 12 characters (no default passwords)")
        if self.langsmith_tracing and not self.langsmith_api_key:
            p.append("LANGSMITH_API_KEY is required when tracing is on")
        if self.log_level.upper() == "DEBUG":
            p.append("LOG_LEVEL=DEBUG is not allowed in production")
        return p

    @model_validator(mode="after")
    def _secure_defaults(self) -> "Settings":
        if self.is_production:
            if self.checkpointer == "memory":
                self.checkpointer = "sqlite"
        elif self.jwt_secret in ("", "change-me-in-production") or len(self.jwt_secret) < 32:
            self.jwt_secret = secrets.token_urlsafe(48)  # development: ephemeral random key
        return self


    include_sample_documents: bool = False  # also index DOCUMENTS_DIR when a remote source is active

    def corpus_dirs(self) -> list[Path]:
        """Folders indexed at start-up. Only the ACTIVE source, so switching never mixes in stale documents."""
        if self.document_source == "local":
            dirs = [self.documents_dir, self.local_cache_dir]
        else:
            dirs = ([self.documents_dir] if self.include_sample_documents else []) + [self.nas_cache_dir]
        return [d for d in dirs if d.exists()]

    def bucket(self, role: str) -> tuple[float, float]:
        raw = getattr(self, f"rate_limit_{role}", "10,0.1")
        cap, refill = raw.split(",")
        return float(cap), float(refill)


class ProductionConfigError(RuntimeError):
    """Raised outside pydantic on purpose: its message names the problems only, never the values."""


def validate_production(s: "Settings") -> "Settings":
    if s.is_production and (problems := s.production_problems()):
        raise ProductionConfigError("production configuration rejected:\n  - " + "\n  - ".join(problems))
    return s


@lru_cache
def get_settings() -> Settings:
    return validate_production(Settings())  # fail fast: no development shortcuts in production
