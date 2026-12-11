# Model selection rationale

| Role | Default | Why |
|---|---|---|
| Supervisor routing, RLM planning (writes Python), final answer | **Claude Sonnet** (`LLM_MODEL_PRIMARY`) | strong instruction following and structured output, reliable code generation for search plans, good adherence to "evidence only + cite" rules, and resists prompt injection well |
| RLM batch analysis (map step), memory summaries | **Claude Haiku** (`LLM_MODEL_FAST`) | many parallel small calls, where latency and cost dominate; the extraction task is simple and its output is validated (doc ids must exist in the batch) |
| Cross-provider fallback | OpenAI `gpt-4o-mini` (`LLM_FALLBACK_MODEL`) | avoids a single-vendor outage; used automatically only if the primary fails |
| On-premises | any OpenAI-compatible server (vLLM, Ollama, TGI), e.g. Llama 3.1 70B / 8B | data residency: no data leaves the bank network; enabled with `LLM_PROVIDER=onprem` |
| Last resort | deterministic heuristics | the assistant still answers extractively from sources when every model is down (and in CI/offline tests) |
| Embeddings | Pinecone Inference `multilingual-e5-large` | multilingual (English, Sinhala and Tamil content is realistic for a Sri Lankan bank), and the whole retrieval stack needs only one vendor key |
| Reranker | Pinecone `bge-reranker-v2-m3` | a cross-encoder improves precision after recall-oriented hybrid search |

All calls go through `llm/provider.py`, so switching vendor, model or on-prem is configuration only. Temperature is 0 for reproducibility.
