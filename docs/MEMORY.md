# Memory design

| Tier | What | Where | Lifetime | Why |
|---|---|---|---|---|
| Working | plan, evidence, tool results, validation for the current turn | `AgentState` | one turn (reset by the input guard) | prevents stale evidence leaking into the next answer |
| Session | messages + rolling summary (refreshed every 3 turns by the fast model) | LangGraph checkpointer, `thread_id = user:session` | session | multi-turn context; the summary keeps long chats within the context window |
| Long-term | facts the user states about themselves ("I work in payments"), past questions, feedback | SQLite (`memory/store.py`) | persistent, per user | personalisation and "you asked about this before" recall across sessions |

**Follow-up resolution**: short, referential questions ("what are the recovery steps in *it*?") are expanded with the previous user turn before retrieval, and the expansion is shown in the activity panel.

**Recall**: long-term facts plus the top 3 past questions by token overlap are injected inside a `<memory>` block that is marked as data.

## Decisions and trade-offs
* **Facts only come from the user's own messages, never from documents or model output.** This stops indirect prompt injection from writing poisoned "memories". Messages that look like an injection attempt are never memorised.
* **Strict per-user isolation**: every key is the authenticated user id from the JWT.
* **Right to be forgotten**: `DELETE /memory` erases a user's long-term memory and is audited.
* **Rule-based fact extraction (POC)**: it's deterministic and cheap. An LLM extractor with a confidence threshold is the next step.
* **Relevance by token overlap (POC)**: embedding similarity over past interactions is a drop-in upgrade through the same `recall()` contract.
* **InMemorySaver checkpointer (POC)**: swap to `PostgresSaver` for durability and multiple API replicas. The graph takes the checkpointer as a parameter.
