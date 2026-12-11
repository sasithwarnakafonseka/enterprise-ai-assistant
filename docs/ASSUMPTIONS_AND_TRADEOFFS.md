# Assumptions and trade-offs

## Assumptions
* The bot belongs to a commercial bank. The brand name is configurable (`BRAND_NAME`), and all documents, people and incidents are fictional mock data.
* Hard-coded users and roles (Option A) are acceptable for the POC. The design keeps a clean seam for Keycloak/OIDC.
* Documents arrive as markdown with front-matter metadata. Other formats would be converted at ingestion.
* "Access level" is the primary data-security boundary (public / internal / confidential / restricted). Department-level restrictions could be added as an extra metadata filter.
* "Last year" means the trailing 365 days from today.
* The demo video length in the brief ("45 minutes") is read as the maximum; the demo script targets about 15–20 minutes.

## Trade-offs
| Decision | Benefit | Cost / mitigation |
|---|---|---|
| Section-level chunks | precise attribution; enables RLM targeted section reads | very long sections would need sub-chunking (not needed for this corpus) |
| Pinecone native sparse-dense (one index, `dotproduct`) | one query, hybrid scored server-side | individual dense/sparse scores aren't returned by Pinecone; the local backend shows them for explainability |
| Namespaces = access levels | RBAC enforced by storage, not prompts | a role query fans out to several namespaces (done concurrently) |
| Heuristic fallback for every LLM call | never crashes; fully offline tests | heuristic answers are extractive and less fluent; the UI flags degraded mode |
| Regex/pattern injection scoring | fast, deterministic, explainable | novel phrasings can slip through, so RBAC, sandbox and validator layers still contain the impact; an LLM classifier is the next step |
| Sandboxed subprocess per execution | strong isolation, empty env, rlimits | about 50 ms overhead per run; acceptable for plan and analysis steps |
| Sequential specialist execution | deterministic, easy to trace and explain | parallel fan-out of independent specialists is possible later (async is already used inside agents) |
| In-memory checkpointer and token buckets | zero infrastructure for the POC | swap to Postgres/Redis for multiple replicas (interfaces in place) |
| MCP over stdio by default, HTTP in compose | simple local dev; real service boundary in deployment | stdio spawns a process per call (~1 s); HTTP mode reuses a running service |
| Validator retries once | bounded latency and cost | a second failure returns the redacted answer with a verification notice |
