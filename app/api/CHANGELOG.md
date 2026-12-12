# api changelog

## 1.5.0 (2026-12-12)

- feat(memory): per-user chat history; old personal data scrubbed; evaluation isolated from real data

## 1.4.0 (2026-12-12)

- feat(security): stay signed in across page refresh; server enforces temporary-password change

## 1.3.0 (2026-12-12)

- feat(security): per-account knowledge access (clearance, departments, document types)

## 1.2.0 (2026-12-12)

- feat(admin): account management, activity log and per-account history

## 1.1.1 (2026-12-11)

- fix(api): health lists every registered module including core

## 1.1.0 (2026-12-11)

- feat(versioning): module version checks, per-module changelogs and compatibility rules
- feat(ingestion): NAS document source with folder-based access classification
- feat(security): Redis-backed server-side sessions and global token buckets
- feat(security): server-side sessions as the default auth mode
- feat(api): root endpoint pointing to UI, docs and health
- feat(api,ui): FastAPI SSE gateway and Streamlit chat with live agent activity panel
- chore: project skeleton, typed settings, structured logging, error taxonomy
