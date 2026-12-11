# Development vs production

| | Development (`make run`) | Production (`make prod-up`) |
|---|---|---|
| Purpose | local work, demos, tests | real users |
| How it runs | local processes (Redis, MCP, API, UI) | Docker containers behind Caddy |
| Entry point | http://localhost:8501, API on :8000 with `/docs` | **HTTPS only** on your domain (automatic certificates); API, MCP and Redis are **never published** |
| Language model | `fake` allowed (offline) | real provider required (Claude, or on-prem) |
| Secrets | random per run, defaults allowed | strong secrets required; `make prod-init` generates them |
| Login passwords | `viewer123` etc. | must be set, ≥ 12 characters; defaults refused |
| Sessions / rate limits | Redis if installed, else memory | Redis required |
| Agent state | memory | durable (SQLite checkpointer): sessions and pending approvals survive restarts |
| API docs | on | off (`/docs`, `/openapi.json` disabled) |
| Containers | n/a | read-only, non-root, `cap_drop: ALL`, resource limits, health checks, always restart, log rotation |

## Going to production
```bash
make prod-init     # once: writes .env.production (mode 600) with random JWT, Redis, MCP and login secrets
# edit .env.production: DOMAIN, ANTHROPIC_API_KEY, PINECONE_API_KEY, LANGSMITH_API_KEY
make prod-check    # validates it with the exact rules the API enforces at start-up
make prod-up       # build and start; Caddy obtains the HTTPS certificate for DOMAIN
make prod-ingest   # load the documents into Pinecone
make prod-logs     # follow logs
```
Point the domain's DNS at the server first, and open ports 80 and 443 only.

## Fail-fast rules
With `ENVIRONMENT=production`, the API refuses to start if any of these is true:
- `LLM_PROVIDER=fake`
- `REDIS_URL` is missing
- the JWT secret is weak
- the MCP service token is short
- any default or short login password is set
- tracing is on without a key
- `LOG_LEVEL=DEBUG`

The error names each problem but never prints a value, so secrets cannot leak into logs.

## Not in this POC (next steps for a bank)
- identity from Keycloak / Active Directory (`AUTH_MODE=jwt`) instead of configured users
- Postgres checkpointer and several API replicas (see [SCALING.md](SCALING.md))
- secrets from a vault (HashiCorp Vault / AWS Secrets Manager) instead of `.env.production`
- centralised logs and alerts, backups of the Redis, audit and checkpoint volumes
- penetration test and a model-risk review before go-live
