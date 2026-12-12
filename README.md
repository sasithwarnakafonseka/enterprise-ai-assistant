# Enterprise AI Assistant

An enterprise-grade conversational assistant for a commercial bank's internal knowledge (policies, architecture documents, runbooks, incident reports, product specifications and meeting notes). It uses LangGraph multi-agent orchestration, a Recursive Language Model (RLM) research agent, Pinecone hybrid search, MCP tools, layered security and full LangSmith observability.

![Architecture](docs/architecture.png)

## Highlights
- **Multi-agent LangGraph**: supervisor (intent, decomposition, routing) → retrieval, research and tools specialists → streaming response → validator → memory. Includes failure isolation per agent and a human-in-the-loop approval node.
- **RLM research**: the agent explores a metadata catalog, writes a Python search plan that runs in a sandbox, retrieves only the targeted sections in concurrent batches, analyses them with depth-limited recursive sub-agents, then aggregates exact statistics.
- **Hybrid retrieval**: Pinecone sparse-dense (BM25 + `multilingual-e5-large`), with one namespace per access level, metadata filters, a cross-encoder reranker and chunk-level attribution.
- **Evaluation**: a 44-question golden set (grounded answers, access control, prompt injection, routing, unanswerable questions, privacy, our-bank-only data) runs through the real agent graph with `make eval`; safety results are hard gates in CI. Latest results: [docs/EVALUATION.md](docs/EVALUATION.md).
- **Security**: RBAC at the data, tool and output layers; prompt-injection defence for both user input and retrieved content; a process-isolated sandbox; citation and clearance validation; PII and secret redaction (including in traces); a hash-chained audit log; JWT, lockout and token-bucket rate limiting. See [docs/SECURITY.md](docs/SECURITY.md).
- **Observability**: the live agent activity panel in the UI, plus LangSmith traces of every turn, agent transition, retrieval, tool and MCP call, and user feedback.
- **Plug-and-play and distributed**: swap LLM (cloud ↔ on-prem), embeddings, vector DB, auth, tools or agents through configuration or contracts. Separate `ui`, `api` and `mcp` services, each module versioned independently. See [docs/MODULES.md](docs/MODULES.md).
- **NAS and S3 ingestion**: indexes internal documents (md, txt, pdf, docx) from a mounted share, encrypted SMB 3, AWS S3 or a local MinIO; the share's folder structure is the access policy, and unclassified files are admin-only. See [docs/NAS.md](docs/NAS.md).
- **Production scaling path**: stateless FastAPI replicas → Redis job queue → autoscaled LangGraph workers, global Redis rate limiter, Postgres checkpointer, Claude or on-prem vLLM. See [docs/SCALING.md](docs/SCALING.md).
- **Admin console**: account management (create, change role or department, disable, reset password, sign out everywhere), a filterable hash-chained activity log, and a per-account history of logins, actions, denials and questions asked.
- **Graceful degradation**: Pinecone → local index; LLM → fallback model → extractive answer; MCP → circuit breaker. Admins can trigger each failure live from the UI.

## How the evaluation criteria map to the code
| Area (weight) | Where |
|---|---|
| Agent architecture (20%) | `app/agents/*`, `docs/ARCHITECTURE.md` (failure isolation, HITL, dispatch) |
| RAG design (15%) | `app/retrieval/*` (section chunking, BM25 + dense hybrid, namespaces, filters, rerank, fallback) |
| LangGraph usage (15%) | `app/agents/graph.py` (typed state, conditional routing, checkpointer, `interrupt`/`Command`, custom stream) |
| RLM implementation (10%) | `app/agents/research_agent.py` |
| Security & guardrails (10%) | `app/security/*`, `docs/SECURITY.md` |
| Observability (10%) | `app/core/observability.py`, `app/core/events.py`, UI activity panel |
| Async engineering (5%) | async FastAPI + SSE, `asyncio.gather` over namespaces, batches and sub-agents, async subprocess sandbox, timeouts |
| RBAC (5%) | `app/security/rbac.py`, enforced in `retrieval/hybrid.py`, `tools/registry.py`, `guardrails.py` |
| Code quality (5%) | typed modules, contracts, 39 offline tests, CI |
| Documentation (5%) | `docs/` |
| Bonus | multi-agent failure handling, HITL approval, reranking, long-term memory, feedback loop, Docker Compose |

## Quick start
One command sets everything up and runs every service (Redis, MCP, API, UI):
```bash
make run
```
It creates the virtual environment, installs dependencies when they change, writes an offline `.env` if you have none, starts a local Redis when one is installed, refreshes the module versions below, and opens http://localhost:8501. Ctrl+C stops everything.

| Command | What it does |
|---|---|
| `make dev` | **development, all in one go**: set up, version checks, tests, rebuild index, NAS sync (if configured), run all services |
| `make run` | set up (first time) and run all services (skips tests) |
| `make test` | run the test suite |
| `make versions` | refresh the module version table in this README |
| `make release m=retrieval v=1.2.0` | release one module (version, changelog, tests, tag) |
| `make tags` | recreate release tags and push them |
| `make up` | run with Docker Compose (development) |
| `make prod-init` / `prod-check` / `prod-up` | production deployment, see below |
| `make help` | list all commands |

For real models, add `ANTHROPIC_API_KEY`, `PINECONE_API_KEY` and `LANGSMITH_API_KEY` to `.env` and set `LLM_PROVIDER=anthropic`, `VECTOR_BACKEND=pinecone`, `EMBEDDING_PROVIDER=pinecone`, `LANGSMITH_TRACING=true`, then run `make ingest` once. Without keys, the default offline `.env` runs the whole system with deterministic fallbacks.

## Production
`make run` is for **development**. For real users:
```bash
make prod-init && make prod-check && make prod-up
```
This runs HTTPS-only behind Caddy, and only ports 80 and 443 are open. The API refuses to start with any development shortcut (fake model, default passwords, weak secrets, no Redis). Agent state is durable. See [docs/PRODUCTION.md](docs/PRODUCTION.md).

## Module versions
<!-- MODULE_VERSIONS:START -->
_Generated by `make versions` - do not edit by hand._

| Module | Version | Last release | Requires |
|---|---|---|---|
| `agents` | **1.3.1** | 2026-12-12 | tools >=1.0.0, retrieval >=1.0.0, security >=1.1.0, llm >=1.0.0, memory >=1.0.0 |
| `api` | **1.5.0** | 2026-12-12 | agents >=1.0.0, security >=1.1.0 |
| `core` | **1.6.2** | 2026-12-12 | - |
| `ingestion` | **1.3.0** | 2026-12-12 | security >=1.0.0 |
| `llm` | **1.0.0** | - | - |
| `mcp_server` | **1.0.0** | - | - |
| `memory` | **1.2.0** | 2026-12-12 | - |
| `retrieval` | **1.4.0** | 2026-12-12 | security >=1.0.0, core >=1.0.0 |
| `security` | **1.5.1** | 2026-12-12 | - |
| `tools` | **1.2.1** | 2026-12-12 | security >=1.1.0, mcp_server >=1.0.0, ingestion >=1.0.0, retrieval >=1.0.0 |

**Tests:** 102 automated tests, fully offline (`make test`).
<!-- MODULE_VERSIONS:END -->

**Docker (distributed)**
```bash
docker compose up --build                    # ui :8501, api :8000, mcp (internal)
docker compose --profile onprem up --build   # + local Ollama model server
```

**Demo users**
| User | Password | Role | Data | Tools |
|---|---|---|---|---|
| viewer | viewer123 | Viewer | public, internal | knowledge search |
| analyst | analyst123 | Analyst | + confidential | + analytics, MCP tools |
| admin | admin123 | Administrator | + restricted | all (+ reindex with approval, audit log) |


## Switching to on-premises AI
```env
LLM_PROVIDER=onprem
ONPREM_BASE_URL=http://gpu-node:8000/v1     # vLLM / Ollama / LM Studio / TGI
EMBEDDING_PROVIDER=onprem
VECTOR_BACKEND=local
```

## Project structure
```
app/
  agents/      LangGraph graph, supervisor, retrieval, research (RLM), tools, response, validator
  retrieval/   chunking, BM25 sparse encoder, embedders, Pinecone + local stores, reranker
  security/    auth, RBAC, injection guard, guardrails, sandbox, redaction, audit, rate limiting
  tools/       secure tool registry/executor, built-in tools, MCP client
  mcp_server/  enterprise data MCP server (dummy data)
  memory/      long-term memory, feedback
  llm/         provider registry + fallbacks
  api/         FastAPI routes (SSE), schemas, auth dependencies
  core/        config, logging, events, observability, errors, chaos
ui/            Streamlit app
data/documents mock bank corpus (generated by scripts/generate_documents.py)
docs/          architecture, security, memory, model selection, modules, trade-offs, demo script
tests/         offline test suite
```

## Documentation
[Architecture](docs/ARCHITECTURE.md) · [Scaling to production](docs/SCALING.md) · [Security](docs/SECURITY.md) · [Memory](docs/MEMORY.md) · [Model selection](docs/MODEL_SELECTION.md) · [Modules & releases](docs/MODULES.md) · [Assumptions & trade-offs](docs/ASSUMPTIONS_AND_TRADEOFFS.md) · [Demo script](docs/DEMO_SCRIPT.md)
