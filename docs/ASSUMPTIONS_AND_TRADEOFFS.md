# Assumptions and trade-offs

## Assumptions
* The assistant belongs to a commercial bank. The brand name is configurable (`BRAND_NAME`). All internal documents, people and incidents are fictional mock data.
* Accounts live in the assistant's own account store, with administrators managing users, roles and per-account knowledge access. In a bank this would be replaced by single sign-on with the bank's identity provider; the authentication module is the seam for that.
* "Access level" (public, internal, confidential, restricted) is the primary data-security boundary. Departments and document types narrow access further for each account.
* Documents can be markdown, text, PDF or Word. Their classification comes from front matter or from the folder they are in (`<level>/<department>/...`). An unclassified document is visible to administrators only (fail closed).
* The public product data from the AnybanQ MCP server is used for one bank only (`OUR_BANK_NAME`, Commercial Bank of Ceylon in the demo). In a real deployment the bank decides whether to use it, and it can be switched off with one setting.
* "Last year" means the trailing 365 days from today.
* The demo video length in the brief ("45 minutes") is read as the maximum.

## Trade-offs
| Decision | Benefit | Cost / mitigation |
|---|---|---|
| Section-level chunks | precise attribution; the research agent can read specific sections | very long sections would need sub-chunking (not needed for this corpus) |
| Pinecone sparse-dense (one index, `dotproduct`) | one query, hybrid scored server-side | individual dense and sparse scores are not returned; the local backend shows them for explainability |
| Namespaces = access levels | access control is enforced by storage, not by prompts | a query fans out to several namespaces (done concurrently) |
| Per-account knowledge access as a metadata filter, re-checked after retrieval and by the validator | narrows access without re-indexing; defence in depth | three checks instead of one; negligible cost |
| Deterministic fallback for every language-model call | never crashes; fully offline tests and demo | fallback answers are extractive and less fluent; the UI flags degraded mode |
| Pattern-based injection scoring | fast, deterministic, explainable | novel phrasings can slip through, so role checks, sandbox and validator still contain the impact; a model-based classifier is the next step |
| Personal data redacted at the input guard | search, the model, memory and traces never see card numbers, ID numbers or personal emails | the assistant cannot use those values even when the user wants it to; that is intended for a bank |
| Sandboxed subprocess per execution | strong isolation, empty environment, resource limits | about 50 ms per run; acceptable for analysis steps |
| Minimum relevance score before answering | "not found" instead of stitching unrelated sources together | thresholds are calibrated per reranker (measured on the evaluation set); a borderline question can be refused |
| Fallback lexical reranker scores the question sentence | context such as "my card is ..." does not dilute the question | a multi-question message is ranked on its question sentences only |
| Incremental Pinecone indexing (fingerprint per section) | re-indexing unchanged documents takes seconds, not minutes | keyword weights of unchanged sections refresh only on a full re-index (`--full`) |
| Pinecone free tier in a US region | free, managed, hosted reranker | about 1–2 s per search from Sri Lanka; production would use a nearby region or on-premises vector storage |
| Session id in a browser cookie, all user data on the server | a refresh keeps you signed in; revocation is instant | Streamlit cannot set an HttpOnly cookie; mitigated by SameSite=Strict, short idle timeout and server-side revocation, and moved to the gateway in production |
| Redis for sessions and rate limits, failing closed | shared across replicas; a store outage never lets traffic through unchecked | during a Redis outage users get a clear 503 instead of service |
| Human approval for privileged actions, with durable checkpoints | approvals survive restarts | adds a step for administrators; only state-changing tools require it |
| Evaluation set written from the documents, run in CI with safety gates | every change is checked for leaks, injections and answer quality | the fixes were tuned against the same set, so it should grow with new cases from real users |
| Modules versioned and released independently | teams can ship on their own schedules; compatibility is checked automatically | more release bookkeeping, automated by `make release` |
| Validator retries once | bounded latency and cost | a second failure returns the redacted answer with a verification notice |
