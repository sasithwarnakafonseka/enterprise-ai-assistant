# Architecture

![Architecture](architecture.png)

## Design goals
1. **Explainable**: every agent step is streamed to the UI and traced in LangSmith.
2. **Secure by construction**: authorisation is enforced in code at the data, tool and output layers, never by the prompt.
3. **Degrades instead of failing**: each dependency has a fallback, and each agent's failure is isolated.
4. **Modular and distributed**: modules have stable contracts, independent versions and separate deployable services.

## Services (distributed deployment)
| Service | Responsibility | Scales | Network |
|---|---|---|---|
| `ui` | Streamlit chat + activity panel; no secrets | horizontally (stateless) | frontend only |
| `api` | FastAPI gateway + LangGraph orchestrator | horizontally once the checkpointer and rate-limit store are moved to Postgres/Redis | frontend + backend + egress |
| `mcp` | enterprise data via MCP (streamable HTTP) | independently | backend (internal, no internet) |
| `ollama` (profile `onprem`) | self-hosted LLM / embeddings | GPU nodes | backend |
| Pinecone, LangSmith, LLM API | managed services | n/a | egress from `api` only |

## Agent graph (LangGraph)
```
input_guard ─(blocked)─► refuse ─────────────────────────────┐
     └► load_memory ► supervisor ─► dispatch ─┐                │
              ┌───────────────────────────────┘                │
   retrieval_agent / research_agent / tools_agent ─► dispatch  │
              │                 └─(privileged)─► human_approval │
              ▼                                                 │
        response_agent ► validator ─(retry once)─► response    │
                              └──────► memory_update ◄─────────┘ ► END
```
* **Supervisor**: intent classification (7 intents), task decomposition, metadata filter extraction, and an ordered plan of specialists. `dispatch` is a conditional edge that runs the next unfinished planned agent, so plans like `retrieval → tools` are executed deterministically.
* **State management**: one typed `AgentState`. Only `messages` has a reducer. Per-turn fields are reset by the input guard so nothing leaks between turns, and session state is persisted by the checkpointer (`thread_id = user:session`).
* **Failure handling ("butterfly effect")**: the `@node` wrapper catches any agent exception, records it in `state.errors`, marks the agent completed and lets the graph continue. Downstream agents see exactly which step failed, the response states what is partial, and the validator still runs. Dependency-level fallbacks: Pinecone → local index; primary LLM → fallback LLM → deterministic heuristic; MCP → circuit breaker + partial answer; tools → timeout status. Admins can trigger each failure from the UI (chaos switches) to demonstrate this.
* **Human-in-the-loop**: privileged tools return `needs_approval`, and the graph `interrupt()`s. The API streams `approval_required`, and only an admin can resume with `Command(resume=…)`. Both the decision and its outcome are audited.

## Recursive Language Model (research agent)
```
catalog (metadata only, role-filtered) ─► stats ─► LLM writes Python plan
   ─► sandbox executes plan over catalog ─► selected doc ids + focus sections
   ─► targeted retrieval per batch (filter doc_id ∈ batch AND section ∈ focus), concurrent
   ─► analyse(batch, depth): if over the context budget, split → 2 sub-agent calls (recursive, depth ≤ 2)
                             else the fast model extracts findings (doc ids validated)
   ─► aggregate: exact counts in code + LLM synthesis with citations
```
The model never sees whole documents or the whole corpus, only the catalog, then selected sections, then batch-sized slices. The activity panel shows the generated plan code, each recursion split and each sub-agent batch.

## Retrieval
* **Chunking**: one chunk per `##` section, so sections can be retrieved precisely. Each chunk carries `doc_id, section, title, document_type, department, access_level, created_date, created_ts, tags, severity, system, root_cause_category`.
* **Dense**: Pinecone Inference `multilingual-e5-large`, or OpenAI / on-prem / local hashing.
* **Sparse**: BM25 encoder (corpus-fitted idf, saturated tf, length normalisation) emitted as Pinecone sparse vectors.
* **Hybrid ranking**: `alpha·dense + (1−alpha)·sparse` (both L2-normalised). In Pinecone this is done by scaling the query vectors on a `dotproduct` index. The local store uses the identical formula, so results are comparable and the fallback is faithful.
* **Namespaces** are access levels, which gives RBAC at the storage layer. Namespaces are queried concurrently with `asyncio.gather`.
* **Reranking**: Pinecone `bge-reranker-v2-m3` cross-encoder, with a lexical fallback.
* **Attribution**: chunk ids are cited inline (`[INC-2026-072#root-cause]`) and checked by the validator.

## Modular, plug-and-play design
| Swap | How | Contract |
|---|---|---|
| LLM provider (cloud ↔ on-prem) | `LLM_PROVIDER=anthropic\|openai\|onprem` + `ONPREM_BASE_URL` | `llm/provider.py` `PROVIDERS` registry |
| Embeddings | `EMBEDDING_PROVIDER=pinecone\|openai\|onprem\|local` | `Embedder` protocol |
| Vector DB | `VECTOR_BACKEND=pinecone\|local` | `query(dense, sparse, namespace, top_k, flt, alpha)` |
| Tools | `@tool(...)` decorator + one row in `rbac.TOOL_PERMISSIONS` | `ToolSpec` |
| Agents | add a node to `AGENTS` in `graph.py` and let the supervisor plan it | `AgentState` in/out |
| Auth | replace `verify_token` with OIDC/Keycloak verification | `Principal` |
| Rate-limit store | implement `BucketStore.take` (e.g. Redis Lua) | `BucketStore` protocol |
| Sandbox | point `run_sandboxed` at a remote sandbox service | `run_sandboxed(code, variables)` |
| MCP transport | `MCP_TRANSPORT=stdio\|http` | MCP protocol |

See [MODULES.md](MODULES.md) for module ownership and independent versioning, and [SCALING.md](SCALING.md) for the 600+ user production topology.
