# retrieval changelog

## 1.4.2 (2026-12-12)

- fix(retrieval): offline reranker keeps only sections close to the best match (no padded answers)

## 1.4.1 (2026-12-12)

- fix(tools): re-index after approval no longer times out on Pinecone; live progress in the chat

## 1.4.0 (2026-12-12)

- perf(retrieval): faster Pinecone search - warm-up, smaller candidate pool, query cache, stage timings

## 1.3.2 (2026-12-12)

- fix(retrieval): with Pinecone's reranker, drop unrelated sections instead of padding answers

## 1.3.1 (2026-12-12)

- maintenance release

## 1.3.0 (2026-12-12)

- feat(eval): golden evaluation set with quality and safety gates, and fixes it found

## 1.2.0 (2026-12-12)

- feat(security): per-account knowledge access (clearance, departments, document types)

## 1.1.0 (2026-12-11)

- feat(versioning): module version checks, per-module changelogs and compatibility rules
- feat(ingestion): NAS document source with folder-based access classification
- docs,ops: architecture diagram, security/memory/model/module docs, demo script, docker compose, CI
- test: security, retrieval, agent graph and API test suite (39 tests, fully offline)
- feat(api,ui): FastAPI SSE gateway and Streamlit chat with live agent activity panel
- feat(security): auth, RBAC, sandbox, guardrails, redaction, audit chain, rate limiting
- feat(retrieval): mock bank corpus, section chunking, BM25 sparse + dense hybrid search
- chore: project skeleton, typed settings, structured logging, error taxonomy
