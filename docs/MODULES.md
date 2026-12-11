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

## Current releases
Run `python scripts/module_versions.py list` for the live list, or open `GET /health`. Each module's history is in `app/<module>/CHANGELOG.md`.

## Releasing a module
```bash
./scripts/release_module.sh retrieval 1.2.0
```
1. Refuses a version that is not higher than the current one, or a tag that already exists.
2. Bumps `app/retrieval/__init__.py`.
3. Writes `app/retrieval/CHANGELOG.md` from the commits that touched the module since its last tag.
4. Checks every module's declared requirements still hold.
5. Runs the tests, then commits `release(retrieval): v1.2.0` and tags `retrieval/v1.2.0`.

## Guard rails
* **CI version check (pull requests):** if a module's code changed but its version did not go up, the build fails and names the release command to run (`scripts/module_versions.py check`).
* **Compatibility rules:** a module declares what it needs, for example `REQUIRES = {"security": ">=1.1.0"}` in `app/api/__init__.py`. CI checks them on every push. The API refuses to start with an incompatible set, and `/health` reports `module_compatibility`.
* **Semantic versioning:** a contract change is a major bump, a new capability is minor, and a fix is a patch.

## Rules
1. **Semantic versioning per module**: a contract change is a major bump, a new capability is minor, and a fix is a patch.
2. **Cross-module imports only through the contract** listed above. Internals can change freely.
3. **Release a module**: `scripts/release_module.sh retrieval 1.1.0` bumps `__version__`, runs the tests and creates the git tag `retrieval/v1.1.0`. CI builds the service image whose code changed.
4. **Services are deployed independently**: `api`, `mcp` and `ui` images carry their own version tags in `docker-compose.yml`.
5. **CODEOWNERS** routes reviews to the owning team, so each team merges independently.
