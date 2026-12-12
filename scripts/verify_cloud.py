"""Prove the cloud services work with YOUR keys, and produce the evidence for the submission.

    make cloud-check            (reads .env; never prints key values)

1. Pinecone: creates the sparse-dense index if missing, ingests every document into one namespace per
   access level, then runs a hybrid query with a metadata filter and the hosted reranker.
2. LangSmith: uploads the golden set as a dataset and runs the whole evaluation with tracing on, so every
   case appears in your LangSmith project as a full agent trace (tag `evaluation`).
3. Language model: reports which provider answered (a real model if a key is set).

Prints the LangSmith project link at the end: open it and take the screenshots for the submission.
"""
from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# evaluation never touches real data: users' chat history, accounts and the audit log go to a throw-away folder
import os as _os  # noqa: E402
import tempfile as _tempfile  # noqa: E402

_os.environ.setdefault("SQLITE_PATH", str(Path(_tempfile.mkdtemp(prefix="eval-state-")) / "assistant.db"))

OK, NO = "  [ok]  ", "  [--]  "


def main() -> int:
    from app.core.config import get_settings

    s = get_settings()
    missing = []
    if not s.pinecone_api_key:
        missing.append("PINECONE_API_KEY (free at app.pinecone.io)")
    if not (s.langsmith_api_key and s.langsmith_tracing):
        missing.append("LANGSMITH_API_KEY and LANGSMITH_TRACING=true (free at smith.langchain.com)")
    if s.vector_backend != "pinecone":
        missing.append("VECTOR_BACKEND=pinecone")
    if s.embedding_provider != "pinecone":
        missing.append("EMBEDDING_PROVIDER=pinecone")
    if missing:
        print("Add these to .env, then run `make cloud-check` again:")
        for m in missing:
            print(NO + m)
        return 2

    from app.core.observability import check_langsmith

    ok, why = check_langsmith()  # fail fast, before the slower Pinecone load
    print((OK if ok else NO) + "LangSmith: " + why)
    if not ok:
        return 1

    print("1. Pinecone")
    from scripts.ingest import ingest

    res = asyncio.run(ingest(local_only=False))
    print(OK + f"index '{s.pinecone_index}': {res.get('documents')} documents, {res.get('chunks')} chunks, "
          f"pinecone={'yes' if res.get('pinecone') else 'NO'}")
    from app.retrieval.hybrid import HybridRetriever

    r = asyncio.run(HybridRetriever().search("How quickly must a suspected security incident be reported?", "analyst",
                                             filters={"document_type": "policy"}))
    print((OK if r.backend == "pinecone" else NO) + f"hybrid query backend={r.backend}, reranker={r.reranker}, "
          f"namespaces={r.namespaces}, top={r.hits[0].id if r.hits else '-'}")
    if r.backend != "pinecone":
        print("     Pinecone query failed and the local index answered - check logs above")
        return 1

    print("2. LangSmith (evaluation with full traces)")
    os.environ.setdefault("LLM_PROVIDER", s.llm_provider)
    from scripts.evaluate import main as evaluate

    code = asyncio.run(evaluate(online=True, langsmith=True, only=None))
    project = s.langsmith_project
    print(OK + f"traces sent to LangSmith project '{project}' (filter by tag: evaluation)")
    print(f"     open: https://smith.langchain.com  ->  Projects  ->  {project}")
    print("3. Language model: " + s.llm_provider + ("" if s.llm_provider != "fake" else
                                                     "  (offline answers; add a model key for real ones)"))
    print("\nResults written to docs/EVALUATION.md and eval/results/latest.json")
    return code


if __name__ == "__main__":
    sys.exit(main())
