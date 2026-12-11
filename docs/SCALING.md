# Scaling to production (600+ concurrent users)

The POC runs the API and the LangGraph orchestrator in one service. Every stateful part sits behind an interface: checkpointer, rate-limit store, memory store, LLM gateway, vector store and sandbox. Scaling therefore means swapping implementations and splitting processes, not rewriting the agents. The whole stack stays **Python**.

![Scaling architecture](scaling.png)

## Target topology
| Layer | Component | Scales by | POC → production swap |
|---|---|---|---|
| Edge | Load balancer (TLS, WAF) | managed | none (new) |
| API | FastAPI replicas: auth, validation, rate limiting, SSE | CPU / connections (HPA) | already stateless; run more replicas |
| Queue | Redis queue (Arq or Celery) | queue depth | `chat/stream` enqueues a job instead of calling `graph.astream` inline |
| Workers | LangGraph agent workers | queue depth (KEDA) | same `build_graph()`; the worker publishes `emit()` events to Redis pub/sub |
| Streaming | Redis pub/sub channel per run | n/a | the API's SSE generator subscribes to `run:{run_id}` instead of the local stream |
| Rate limiting | Global token buckets in Redis (atomic Lua) | n/a | implement `BucketStore.take()`; `RateLimiter` is unchanged |
| LLM | LLM gateway → Claude API **or** on-prem vLLM (continuous batching, GPU autoscaling) | tokens/s, GPU utilisation | `LLM_PROVIDER=onprem`, `ONPREM_BASE_URL` |
| State | Postgres: LangGraph checkpointer, chat history, long-term memory, feedback, audit chain | managed HA | `build_graph(checkpointer=PostgresSaver(...))`; SQLite stores → Postgres |
| Cache | Redis: sessions, JWT deny-list, retrieval cache | managed | `auth._revoked` → Redis set with TTL |
| Retrieval | Pinecone serverless | managed | none (already managed) |
| Tools | MCP services, sandbox service (gVisor/Firecracker) | per service | `MCP_TRANSPORT=http`; `run_sandboxed()` → remote call |

## Request flow
1. The load balancer routes to any API replica, which verifies the JWT, validates input and charges the user's Redis token bucket.
2. The API enqueues `{run_id, user, session_id, message}` and immediately opens an SSE stream subscribed to `run:{run_id}`.
3. A worker picks up the job, loads the session from the Postgres checkpointer, runs the graph, and publishes every activity event and token to `run:{run_id}`.
4. Human-in-the-loop: the interrupt is persisted in Postgres, so the admin's `/chat/resume` can be served by **any** replica and any worker.
5. The final state is persisted, and the SSE stream closes on the `final` event.

## Capacity sketch (600 concurrent users)
* Assume about 20% are actively asking at any moment → ~120 in-flight turns. An average turn takes ~10 s, with research turns at ~30 s.
* Workers are I/O-bound (LLM, Pinecone, MCP), so one async worker process handles ~20–30 concurrent graph runs → **4–6 worker pods**, plus headroom to autoscale to 10.
* API replicas only hold SSE connections: **2–3 replicas** are enough for 600 open streams.
* LLM throughput is the real limit. The global rate limiter protects the provider quota, and expensive intents (deep research) already cost more tokens per user. For on-prem, vLLM continuous batching on 2× A100-class GPUs serves an 8B model for this load. A 70B model needs tensor parallelism.

## Reliability
* Workers are idempotent per `run_id`, and the queue gives at-least-once delivery with a retry limit and a dead-letter queue.
* A worker crash mid-turn resumes from the last LangGraph checkpoint.
* Existing degradation paths still apply per worker: Pinecone → local index, LLM → fallback → heuristic, MCP circuit breaker.
* Readiness and liveness probes use `/health`. Rolling deploys work per service, and modules are versioned independently (see [MODULES.md](MODULES.md)).

## Why not split into other languages (e.g. Go for API/workers)?
LangGraph, the RLM sandbox and the tool layer are Python. A Go API would only proxy to Python workers, adding a network hop and a second codebase without removing the Python dependency. Async FastAPI is enough for I/O-bound streaming at this scale. If a polyglot edge ever becomes necessary, the queue and pub/sub contract above make it a drop-in.
