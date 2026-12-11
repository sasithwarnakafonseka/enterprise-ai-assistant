# Modules, ownership and independent releases

Each package under `app/` is a module with its own `__version__`, its own owner in `CODEOWNERS`, and a stable contract (the functions and classes other modules import). Teams can work on and release one module without coordinating a full-system release.

| Module | Contract other modules depend on | Version |
|---|---|---|
| `app/agents` | `build_graph()`, `AgentState` | `app/agents/__init__.py` |
| `app/retrieval` | `get_retriever().search(...)`, `RetrievalResult`, `Hit` | `app/retrieval/__init__.py` |
| `app/security` | `rbac`, `auth.verify_token`, `guardrails`, `run_sandboxed`, `get_audit` | `app/security/__init__.py` |
| `app/tools` | `@tool`, `execute(...)`, `ToolOutcome` | `app/tools/__init__.py` |
| `app/ingestion` | `DocumentSource` (`list_files`, `read_bytes`), `sync()` | `app/ingestion/__init__.py` |
| `app/memory` | `get_memory()` | `app/memory/__init__.py` |
| `app/llm` | `get_llm().structured/generate/stream` | `app/llm/__init__.py` |
| `app/mcp_server` | MCP tool names and argument schemas | `app/mcp_server/__init__.py` |
| `app/api` | HTTP + SSE API | `app/api/__init__.py` |
| `ui` | consumes the HTTP API only | image tag |

Live versions are reported by `GET /health` and shown in the UI sidebar.

## Rules
1. **Semantic versioning per module**: a contract change is a major bump, a new capability is minor, and a fix is a patch.
2. **Cross-module imports only through the contract** listed above. Internals can change freely.
3. **Release a module**: `scripts/release_module.sh retrieval 1.1.0` bumps `__version__`, runs the tests and creates the git tag `retrieval/v1.1.0`. CI builds the service image whose code changed.
4. **Services are deployed independently**: `api`, `mcp` and `ui` images carry their own version tags in `docker-compose.yml`.
5. **CODEOWNERS** routes reviews to the owning team, so each team merges independently.
