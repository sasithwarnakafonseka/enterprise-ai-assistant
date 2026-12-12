# core changelog

## 1.6.2 (2026-12-12)

- perf(retrieval): faster Pinecone search - warm-up, smaller candidate pool, query cache, stage timings

## 1.6.1 (2026-12-12)

- fix(observability): evaluation passes the .env LangSmith key and redacting tracer; EU endpoint; key check

## 1.6.0 (2026-12-12)

- feat(eval): golden evaluation set with quality and safety gates, and fixes it found

## 1.5.0 (2026-12-12)

- feat(tools): our bank's public product data from the AnybanQ MCP, scoped to our bank only

## 1.4.0 (2026-12-12)

- feat(ingestion): DOCUMENT_SOURCE switch (local | folder | smb | s3), local by default

## 1.3.1 (2026-12-12)

- fix(dev): own Redis on port 6380 so a Homebrew Redis on 6379 can no longer break login

## 1.3.0 (2026-12-12)

- feat(ingestion): S3 / MinIO document source with local dev account

## 1.2.0 (2026-12-11)

- feat(deploy): production profile separate from development

## 1.1.0 (2026-12-11)

- feat(versioning): module version checks, per-module changelogs and compatibility rules
- feat(ingestion): NAS document source with folder-based access classification
- feat(security): Redis-backed server-side sessions and global token buckets
- feat(security): server-side sessions as the default auth mode
- docs,ops: architecture diagram, security/memory/model/module docs, demo script, docker compose, CI
- feat(api,ui): FastAPI SSE gateway and Streamlit chat with live agent activity panel
- feat(agents): LangGraph multi-agent orchestration with RLM research and HITL
- feat(security): auth, RBAC, sandbox, guardrails, redaction, audit chain, rate limiting
- feat(retrieval): mock bank corpus, section chunking, BM25 sparse + dense hybrid search
- chore: project skeleton, typed settings, structured logging, error taxonomy
