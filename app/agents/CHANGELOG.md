# agents changelog

## 1.4.0 (2026-12-12)

- feat(tools): 'what documents do I have' and 'are our systems live' answered

## 1.3.2 (2026-12-12)

- fix(tools): re-index after approval no longer times out on Pinecone; live progress in the chat

## 1.3.1 (2026-12-12)

- fix(agents): 'how many' fact questions no longer trigger incident statistics; make run loads Pinecone

## 1.3.0 (2026-12-12)

- feat(eval): golden evaluation set with quality and safety gates, and fixes it found

## 1.2.0 (2026-12-12)

- feat(tools): our bank's public product data from the AnybanQ MCP, scoped to our bank only

## 1.1.1 (2026-12-12)

- feat(security): per-account knowledge access (clearance, departments, document types)

## 1.1.0 (2026-12-11)

- feat(versioning): module version checks, per-module changelogs and compatibility rules
- feat(ingestion): NAS document source with folder-based access classification
- feat(security): fail-closed security nodes and guarded streaming
- feat(agents): readable formatting of tool results in deterministic answer mode
- feat(api,ui): FastAPI SSE gateway and Streamlit chat with live agent activity panel
- feat(agents): LangGraph multi-agent orchestration with RLM research and HITL
- chore: project skeleton, typed settings, structured logging, error taxonomy
