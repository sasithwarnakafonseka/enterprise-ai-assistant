# Security design

The assistant is a bank's internal system, so the threat model assumes **every input is hostile**: the user's message, retrieved documents (indirect prompt injection), model output, tool arguments, and code written by the model. Controls are layered so that a single bypass never grants data or actions the authenticated role does not already have.

## Threat model → controls

| Threat | Where it enters | Controls | Code |
|---|---|---|---|
| Instruction override ("ignore previous instructions") | user message | NFKC normalisation (defeats full-width/homoglyph tricks), control/zero-width char stripping, pattern scoring incl. base64-decoded payloads, block ≥ 0.6 risk, audit entry | `security/content_guard.py`, `security/guardrails.py`, `agents/guard.py` |
| Indirect injection via documents | retrieved chunks | every chunk scanned; instruction-like lines replaced with `[REMOVED…]` before any prompt; evidence wrapped in `<document>` delimiters; system prompt marks document content as data | `retrieval/hybrid.py`, `content_guard.sanitize_retrieved`, `agents/prompts.py` |
| Data exfiltration (other teams' or restricted docs) | any | **RBAC at the data layer**: Pinecone namespace per access level; a role can only query its namespaces; caller filters can only *narrow* clearance; RLM planner only sees the role-filtered catalog; validator re-checks the clearance of every cited chunk | `security/rbac.py`, `retrieval/hybrid.py`, `research_agent.py`, `guardrails.check_output` |
| Prompt / secret leakage | model output | random canary token in the system prompt, so output containing it is blocked; secret, card (Luhn), NIC and phone redaction on output, logs **and** LangSmith traces | `guardrails.py`, `redaction.py`, `core/observability.py` |
| Tool abuse ("pretend I'm admin and call reindex") | user / model | role comes only from the verified JWT in graph state; the executor enforces RBAC in code; strict pydantic schemas (`extra=forbid`, length/pattern limits); string arguments scanned; privileged tools need **human approval** (LangGraph `interrupt`) that only an admin can resume | `tools/registry.py`, `agents/tools_agent.py`, `api/routes.py` |
| Unsafe code execution | RLM plans, analysis tool | AST allow-list (no imports, dunders, eval/exec/open/getattr…), fresh `python -I -S` subprocess with an **empty environment** (no API keys reachable), rlimits on CPU, memory, file descriptors and file writes, wall-clock kill, JSON-only boundary | `security/sandbox.py`, `sandbox_worker.py` |
| Hallucinated citations | model output | citations must match chunk ids retrieved *this turn*; unknown ids are stripped; an ungrounded answer is regenerated once with validator feedback | `guardrails.check_output`, `response_agent.validator` |
| Brand / compliance risk | model output | brand rules (no guaranteed returns, no personal investment advice, no competitor promotion, no claim to be human, professional tone), with a retry when broken | `guardrails.BRAND_RULES` |
| Credential attacks | `/auth/login` | PBKDF2-SHA256 (210k iterations, per-user salt), constant-time compare, uniform timing for unknown users, 5-failure lockout, per-IP login throttling | `security/auth.py` |
| Token forgery / replay / theft | API | **Server-side sessions (default)**: the client holds only an opaque random 256-bit id; user, role and expiry live on the server; only `sha256(id)` is stored; 30-min idle and 8-h absolute timeouts; bound to the client's user-agent; logout deletes the session; admins revoke all of a user's sessions at once; role re-read on every request. The UI keeps the id in Streamlit's server-side session state, never in browser storage or cookies. Optional `AUTH_MODE=jwt` (HS256, required claims, `alg=none` rejected, jti deny-list) for an external identity provider | `sessions.py`, `auth.py`, `api/routes.py` |
| Abuse / DoS | API | per-user token bucket with role-specific capacity and refill; expensive intents cost more tokens (deep research = 3); 64 KB body limit; 4,000-char messages; recursion limit; per-tool timeouts; MCP circuit breaker | `rate_limit.py`, `main.py`, `mcp_client.py` |
| Cross-user leakage | sessions / memory | thread id = `user_id:session_id` taken from the token; long-term memory keyed by user id; facts stored only from the user's own messages, never from documents (prevents memory poisoning); right-to-be-forgotten endpoint | `api/routes.py`, `memory/store.py` |
| Lateral movement | infrastructure | MCP service on an internal-only network, service-to-service bearer token, DNS-rebinding host allow-list; containers read-only, non-root, `cap_drop: ALL`, `no-new-privileges`; UI cannot reach backend services directly | `mcp_server/server.py`, `docker-compose.yml`, `Dockerfile` |
| Account misuse | admin console | accounts in a persistent store; new and reset passwords are random, shown once and must be changed at first sign-in (12+ characters); a role change or disable ends that user's sessions immediately; admins cannot change their own role or disable themselves; the last active admin cannot be removed; every account action and every history view is audited | `accounts.py`, `api/routes.py`, `ui/admin_console.py` |
| Repudiation / tampering | audit | append-only SHA-256 hash-chained audit log (logins, denials, tool runs, approvals, blocks, chaos changes); `verify()` detects any edited or deleted row | `security/audit.py` |
| Web attacks | HTTP | HSTS, CSP `default-src 'none'`, `X-Frame-Options: DENY`, nosniff, no-store, restricted CORS, uniform error envelope (no stack traces) | `main.py` |

## Defence in depth: the "viewer asks for restricted data" path
1. The input guard scores the request; if it's malicious it never reaches a model.
2. The supervisor may still plan a tool call, but the **executor** denies it (`status=denied`, audited, visible in the activity panel).
3. Retrieval cannot return restricted chunks, because the viewer's namespaces don't include them.
4. Even if a model invented a restricted chunk id, the **validator** strips it (unknown or out-of-clearance citation).
5. The answer explains the denial politely and in line with the brand.

## Tests
`tests/test_security.py` covers injection variants (plain, homoglyph, base64), sandbox escapes, `alg=none` JWT forgery, lockout, token bucket, redaction, citation and clearance enforcement, canary leakage and audit-chain tampering. `tests/test_agents.py` shows that tools never run for a blocked request and that viewers are denied MCP data.

## Production hardening checklist (beyond the POC)
- Replace the hard-coded users with Keycloak/OIDC (only `auth.verify_token` changes) and keep RBAC claims in the IdP.
- Move the token bucket and JWT deny-list to Redis (the `BucketStore` protocol is already in place) for multi-replica deployments.
- Run the sandbox as a separate gVisor/Firecracker service (`run_sandboxed` is the only call site).
- Add an LLM-based injection classifier as a second opinion next to the pattern scorer.
- Use mTLS between services, secrets from a vault, and WORM storage for the audit log.

## Per-account knowledge access

On top of role-based access, an administrator can narrow what each person's Knowledge Assistant may search and cite
(Admin console → Accounts → Manage account → Knowledge access):

| Setting | Meaning | Rule |
|---|---|---|
| Highest classification | public / internal / confidential / restricted | Can only lower the role's maximum, never raise it |
| Departments | e.g. payments, hr, treasury | Empty = all. Public documents stay visible to everyone |
| Document types | policy, runbook, incident, architecture, product_spec, meeting_notes | Empty = all |

Enforcement is layered: the levels decide which vector-store namespaces are queried, departments and types become a
metadata filter on the query, results are filtered again after retrieval, and the output validator removes any
citation outside the caller's scope. The scope is read from the account store on every request, so a change applies
to the person's next question and every change is written to the audit log.

## Our bank's public data (AnybanQ MCP), scoped to our bank only

The `our_bank_products` tool reads public product data (products, cards, loan instalments, card offers,
branches, hotlines, bank and SWIFT codes, transfer fees, financials) from the AnybanQ MCP server
(`https://anybanq.lk/api/mcp`). AnybanQ lists every Sri Lankan bank, so the "our bank only" rule is enforced in code:

1. **Allow-listed upstream tools.** Only tools that take a single bank are reachable. Cross-bank rankings, best-rate tables and comparisons are not.
2. **Forced bank argument.** The `bank` argument is always `OUR_BANK_NAME`; the model cannot pick another bank.
3. **Result filtering.** Every item whose bank is not ours is dropped. Names must match exactly, so "Commercial Credit & Finance" is not "Commercial Bank". If a whole answer is about another bank, it is rejected.
4. **Untrusted upstream.** The host must be on the allow-list and use https. Every text field is scanned for injected instructions. Results are size-capped, and the tool has its own circuit breaker and timeout.
5. **Privacy.** Free text such as a search phrase or a town is redacted (card numbers, NIC, phone, email) before it leaves the bank. No customer or user identity is ever sent.

Settings: `BANK_DATA_ENABLED`, `BANK_DATA_MCP_URL`, `BANK_DATA_ALLOWED_HOSTS`, `OUR_BANK_NAME`, `OUR_BANK_ALIASES`.
All roles may use it because the data is public.

## Sessions: id in the browser, everything else on the server

- **Browser:** keeps only the opaque session id in the `eaa_sid` cookie (`SameSite=Strict`, `Secure` over https, at most 8 hours), so a page refresh does not sign you out. The id is random, carries no data, and the server stores only its SHA-256 hash.
- **Server (Redis):** keeps who the user is, their role and knowledge access, the idle timeout (30 minutes) and the absolute lifetime (8 hours). All of it is checked on every request.
- **Ending a session:** sign-out, expiry, a role change, disabling the account or "sign out everywhere" ends it on the server immediately. A leftover cookie is then useless and is cleared on the next page load.
- **Session limit:** at most 5 sessions per user. A sixth sign-in ends the oldest session only.
- **Temporary passwords:** the server refuses every request except "change password", "who am I" and sign-out until a temporary password is changed. A page refresh cannot skip this.
- **Trade-off:** Streamlit cannot set an HttpOnly cookie, so page scripts could read the id. This is mitigated by `SameSite=Strict`, the short idle timeout, server-side revocation, and the absence of raw HTML rendering in the UI. In production, the HTTPS proxy can be moved to an HttpOnly cookie set by the gateway.
