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

## Access to knowledge, per account
Roles set the maximum classification level. An administrator can narrow each account further: a lower level, chosen departments, and chosen document types. The scope is read from the account store on every request and enforced in three places: which namespaces are queried, a metadata filter on the query, and a re-check after retrieval. The validator then removes any citation outside the caller's scope. "What documents do I have?" lists only what the caller may see.

## Tools and enterprise systems
* **Enterprise systems (MCP):** staff directory and on-call, service catalogue with live status, incident tracker. Each tool has its own circuit breaker.
* **Our bank's public product data (AnybanQ MCP server):** products, card offers, loan instalments, branches, hotlines, bank codes and transfer fees. It is scoped in code to one bank: allow-listed upstream tools, the bank argument is forced, every result is filtered, the host is allow-listed, and text is scanned for injected instructions.
* **Python analysis:** an isolated sandbox over structured records only.
* **Privileged tools:** re-index and NAS sync pause for human approval, and resume from a durable checkpoint.

## Sessions and history
The browser holds only an opaque session id. Identity, role, knowledge access and expiry stay on the server (Redis), are checked on every request, and can be revoked instantly. Each user's conversations are stored with personal data already removed. Users can reopen or delete their own conversations and never see anyone else's.

## Evaluation
A 47-question golden set (`eval/golden_set.json`) runs through the real agent graph with `make eval`. It covers grounded answers, access control, prompt injection, routing, unanswerable questions, personal data and our-bank-only data. Safety results are hard gates in CI. `make cloud-check` runs the same set on Pinecone with every case traced in LangSmith. Results are in [EVALUATION.md](EVALUATION.md).

## Scaling plan
The services are already split (assistant API, enterprise-systems server, web app, Redis, vector database), and every request carries its own identity and state, so the system scales in stages without a redesign.

| Stage | Users | What changes | Why |
|---|---|---|---|
| **1. Pilot (today)** | up to a few hundred | One API instance runs the agents in-process and streams answers. Redis holds sessions and rate limits. Pinecone serverless. Checkpoints in SQLite. | Simplest setup that is still secure, observable and resilient |
| **2. Department** | about 1,000 | Several API replicas behind the gateway (they are stateless; sessions and limits are already shared in Redis). Checkpoints, audit log and accounts move to Postgres. The enterprise-systems server runs as a replicated service. | Horizontal scale and high availability with no code changes to the agents |
| **3. Bank-wide** | 10,000 and more | **Job queue and agent workers** (below). Autoscaling on queue length. A cache for frequent questions. Model routing: a small fast model for routing and simple answers, a large model only for research. Vector database and language model in a nearby region or on-premises. | Throughput, predictable latency and cost under peak load |

### Job queue and agent workers (stage 3)
1. The API checks identity, rate limit and input, then puts `{run_id, user, session_id, question}` on a Redis queue and immediately opens the answer stream for the user.
2. Agent workers take jobs from the queue and run the same agent graph. Each step's progress is published to a per-run channel, which the API relays to the browser, so the user experience is unchanged.
3. **Priority lanes:** quick questions and administrator actions go ahead of long research jobs, so one heavy question never slows everyone else down.
4. **Reliability:** jobs are idempotent per `run_id`. A job whose worker dies is picked up again, and repeated failures go to a dead-letter queue for review. Paused approvals stay in the durable checkpoint, not in the queue.
5. **Back-pressure:** when the queue is longer than a set limit, new requests get a clear "busy, try again shortly" instead of timing out. Workers scale up automatically on queue length.
6. **Trade-off:** one extra hop through Redis (tens of milliseconds) and more parts to operate, which is why it is planned for stage 3 and not built for the pilot. Details are in [SCALING.md](SCALING.md).

### Reliability, security and operations at scale
* **High availability:** at least two instances of every service, Redis with automatic failover, managed Postgres with backups, and a disaster-recovery site for the on-premises model and vector storage.
* **Security:** single sign-on with the bank's identity provider, secrets in a vault, encrypted service-to-service traffic, all data kept in Sri Lanka where regulation requires it, and a model-based prompt-injection classifier added to the current pattern checks.
* **Operations:** service-level objectives for answer time, error rate and refusal rate, dashboards and alerts on them, sampled tracing in production, and the evaluation set run on every release plus regularly against live traffic samples.
* **Cost control:** the answer cache, small-model routing, per-role rate limits, and usage reports per department.

## Feature roadmap
| Phase | Timeline | Features |
|---|---|---|
| **1. Production readiness** | 0–3 months | Single sign-on; job queue and workers; Postgres for state; answer cache; the evaluation set extended with real user questions and run against the production model; user feedback feeding the evaluation set; model-based injection classifier |
| **2. More knowledge, more users** | 3–6 months | More sources (document management, wiki, ticketing); users upload documents with an approval and classification workflow; Sinhala and Tamil questions and answers (the embedding model is already multilingual); an admin analytics dashboard (usage, refusals, cost, top unanswered questions) |
| **3. From answers to actions** | 6–12 months | Agents that act with human approval (open a ticket, draft an incident report, prepare a change request); department-specific assistants on the same platform; the on-premises model as the default for confidential data; a reranker tuned on the bank's own documents; continuous red-team testing |
