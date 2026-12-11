from app.core import chaos
from app.retrieval.hybrid import get_retriever
from app.retrieval.sparse import BM25Encoder, sparse_dot, tokenize
from app.retrieval.stores import matches_filter


def test_tokenizer_keeps_identifiers():
    toks = tokenize("See INC-2026-072 for payments")
    assert "inc-2026-072" in toks and "payment" in toks


def test_bm25_prefers_matching_doc():
    enc = BM25Encoder().fit(["connection pool exhaustion database", "certificate expiry tls", "retry storm gateway"])
    q = enc.encode_query("pool exhaustion")
    scores = [sparse_dot(q, enc.encode_document(t)) for t in ["connection pool exhaustion database", "certificate expiry tls"]]
    assert scores[0] > scores[1] == 0


def test_filter_language():
    meta = {"document_type": "incident", "created_ts": 20260301, "tags": ["payments", "outage"]}
    assert matches_filter(meta, {"document_type": "incident", "created_ts": {"$gte": 20260101}})
    assert matches_filter(meta, {"tags": {"$in": ["payments"]}})
    assert not matches_filter(meta, {"document_type": {"$in": ["policy"]}})


async def test_hybrid_scores_and_attribution():
    res = await get_retriever().search("connection pool exhaustion root cause", "viewer")
    top = res.hits[0]
    assert top.dense_score is not None and top.sparse_score is not None
    assert top.metadata["doc_id"] and top.metadata["section"]


async def test_rbac_at_data_layer():
    viewer = await get_retriever().search("HSM key management security architecture", "viewer", top_k=10)
    admin = await get_retriever().search("HSM key management security architecture", "admin", top_k=10)
    assert all(h.metadata["access_level"] in ("public", "internal") for h in viewer.hits)
    assert any(h.metadata["access_level"] == "restricted" for h in admin.hits)


async def test_filter_cannot_widen_clearance():
    res = await get_retriever().search("security architecture", "viewer", filters={"access_level": "restricted"})
    assert res.hits == []


async def test_vector_db_outage_degrades_gracefully():
    chaos.enable("vector_db")
    res = await get_retriever().search("certificate rotation", "viewer")
    assert res.degraded and res.backend == "local" and res.hits
