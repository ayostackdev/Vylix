from __future__ import annotations

from types import SimpleNamespace

import numpy as np

from app.services.qdrant_hybrid import (
    MAX_MERGED_PARENT_TOKENS,
    QDRANT_PREFETCH_LIMIT,
    QDRANT_RERANK_LIMIT,
    QdrantHybridStore,
)


class _FakeEmbedding:
    supports_sparse = True
    supports_colbert = True

    def __init__(self) -> None:
        self.hybrid_calls: list[list[str]] = []

    def embed_hybrid(self, texts: list[str]):
        self.hybrid_calls.append(texts)
        dense = [[1.0] + [0.0] * 1023 for _ in texts]
        sparse = [{8: 0.5, 2: 0.25} for _ in texts]
        return dense, sparse

    def embed_colbert(self, texts: list[str]) -> list[np.ndarray]:
        return [
            np.asarray([[1.0, 0.0]] if text != "poor match" else [[0.0, 1.0]])
            for text in texts
        ]


class _FakeClient:
    def __init__(self, points=None) -> None:
        self.points = points or []
        self.created_collection = None
        self.payload_indexes = []
        self.deleted = []
        self.upserted = []
        self.query = None

    def collection_exists(self, _collection_name: str) -> bool:
        return False

    def create_collection(self, **kwargs) -> None:
        self.created_collection = kwargs

    def create_payload_index(self, **kwargs) -> None:
        self.payload_indexes.append(kwargs)

    def delete(self, **kwargs) -> None:
        self.deleted.append(kwargs)

    def upsert(self, **kwargs) -> None:
        self.upserted.extend(kwargs["points"])

    def query_points(self, **kwargs):
        self.query = kwargs
        return SimpleNamespace(points=self.points)


def _store(client: _FakeClient, embedding: _FakeEmbedding | None = None):
    return QdrantHybridStore(
        url="http://qdrant.test",
        collection_name="materials",
        embedding_function=embedding or _FakeEmbedding(),
        client=client,
        upsert_batch_size=2,
    )


def _payload(
    *,
    parent_id: str = "doc:parent:0",
    raw_text: str = "good match",
    chunk_order: int = 0,
    page_start: int = 2,
    page_end: int = 2,
    parent_tokens: int = 120,
) -> dict:
    return {
        "user_id": "user-1",
        "course_id": "course-1",
        "doc_id": "doc-1",
        "doc_title": "Notes",
        "doc_type": "lecture_notes",
        "section_path": "1 Mechanics",
        "parent_id": parent_id,
        "parent_text": "Full section context",
        "parent_token_count": parent_tokens,
        "raw_chunk_text": raw_text,
        "page_start": page_start,
        "page_end": page_end,
        "chunk_order": chunk_order,
        "is_shared": True,
    }


def test_collection_uses_named_dense_sparse_vectors_and_required_indexes():
    client = _FakeClient()
    store = _store(client)

    schema = client.created_collection
    assert schema["vectors_config"]["dense"].size == 1024
    assert schema["vectors_config"]["dense"].distance.name == "COSINE"
    assert schema["sparse_vectors_config"]["sparse"].modifier.name == "IDF"
    assert [index["field_name"] for index in client.payload_indexes] == [
        "user_id",
        "course_id",
        "doc_id",
        "doc_type",
        "parent_id",
        "is_shared",
    ]
    assert store.collection_name == "materials"


def test_upsert_converts_bge_sparse_weights_to_named_qdrant_vectors():
    client = _FakeClient()
    store = _store(client)
    count = store.upsert_document(
        document_id="doc-1",
        payloads=[_payload()],
        encoded_hybrid=([[1.0] + [0.0] * 1023], [{8: 0.5, 2: 0.25}]),
    )

    assert count == 1
    point = client.upserted[0]
    assert point.vector["dense"][0] == 1.0
    assert point.vector["sparse"].indices == [2, 8]
    assert point.vector["sparse"].values == [0.25, 0.5]
    assert point.payload["raw_chunk_text"] == "good match"


def test_delete_document_targets_qdrant_points_by_document_id():
    client = _FakeClient()
    store = _store(client)

    store.delete_document("doc-1")

    assert len(client.deleted) == 1
    selector = client.deleted[0]["points_selector"]
    condition = selector.filter.must[0]
    assert condition.key == "doc_id"
    assert condition.match.value == "doc-1"


def test_query_prefetches_dense_sparse_fuses_reranks_and_merges_siblings():
    points = [
        SimpleNamespace(id="point-1", payload=_payload(raw_text="good match", chunk_order=4)),
        SimpleNamespace(
            id="point-2",
            payload=_payload(
                raw_text="second good match",
                chunk_order=5,
                page_start=3,
                page_end=4,
            ),
        ),
    ]
    client = _FakeClient(points)
    embedding = _FakeEmbedding()
    store = _store(client, embedding)

    results = store.query(
        "query",
        user_id="user-1",
        course_id="course-1",
        doc_type="lecture_notes",
    )

    assert len(embedding.hybrid_calls) == 1
    assert len(client.query["prefetch"]) == 2
    assert [branch.using for branch in client.query["prefetch"]] == [
        "dense",
        "sparse",
    ]
    assert all(
        branch.limit == QDRANT_PREFETCH_LIMIT
        for branch in client.query["prefetch"]
    )
    assert client.query["query"].fusion.name == "RRF"
    assert client.query["limit"] == QDRANT_PREFETCH_LIMIT
    assert len(results) == 1
    assert results[0]["payload"]["raw_chunk_text"] == "Full section context"
    assert results[0]["payload"]["page_start"] == 2
    assert results[0]["payload"]["page_end"] == 4
    assert results[0]["payload"]["chunk_order"] == 4
    assert QDRANT_RERANK_LIMIT == 20


def test_auto_merge_keeps_oversized_parent_as_child_results():
    client = _FakeClient()
    store = _store(client)
    results = store._auto_merge(
        [
            {"id": "p1", "payload": _payload(raw_text="first", parent_tokens=MAX_MERGED_PARENT_TOKENS + 1), "score": 0.9},
            {"id": "p2", "payload": _payload(raw_text="second", chunk_order=1, parent_tokens=MAX_MERGED_PARENT_TOKENS + 1), "score": 0.8},
        ]
    )

    assert [result["payload"]["raw_chunk_text"] for result in results] == [
        "first",
        "second",
    ]
