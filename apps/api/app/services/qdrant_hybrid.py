from __future__ import annotations

import logging
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from app.services.post_parse_chunking import count_bge_tokens

logger = logging.getLogger(__name__)

QDRANT_PREFETCH_LIMIT = 60
QDRANT_RERANK_LIMIT = 20
MAX_MERGED_PARENT_TOKENS = 1500


class QdrantHybridStore:
    def __init__(
        self,
        *,
        url: str,
        api_key: str = "",
        collection_name: str,
        embedding_function: Any,
        upsert_batch_size: int = 64,
        client: Any | None = None,
    ) -> None:
        try:
            from qdrant_client import QdrantClient, models
        except ImportError as exc:
            raise RuntimeError(
                "qdrant-client is required when the Qdrant sidecar is enabled."
            ) from exc
        if not url and client is None:
            raise ValueError("QDRANT_URL is required when QDRANT_ENABLED is true.")
        if not getattr(embedding_function, "supports_sparse", False):
            raise ValueError("Qdrant hybrid search requires the BGE-M3 embedding provider.")
        if not getattr(embedding_function, "supports_colbert", False):
            raise ValueError("Qdrant hybrid search requires BGE-M3 ColBERT reranking.")

        self.models = models
        self.client = client or QdrantClient(
            url=url,
            api_key=api_key or None,
            timeout=30,
        )
        self.collection_name = collection_name
        self.embedding_function = embedding_function
        self.upsert_batch_size = upsert_batch_size
        self._ensure_collection()

    def _ensure_collection(self) -> None:
        models = self.models
        if not self.client.collection_exists(self.collection_name):
            self.client.create_collection(
                collection_name=self.collection_name,
                vectors_config={
                    "dense": models.VectorParams(
                        size=1024,
                        distance=models.Distance.COSINE,
                    )
                },
                sparse_vectors_config={
                    "sparse": models.SparseVectorParams(
                        modifier=models.Modifier.IDF,
                    )
                },
            )
        else:
            params = self.client.get_collection(
                self.collection_name
            ).config.params
            dense = (
                params.vectors.get("dense")
                if isinstance(params.vectors, dict)
                else None
            )
            sparse = (
                params.sparse_vectors.get("sparse")
                if isinstance(params.sparse_vectors, dict)
                else None
            )
            if (
                dense is None
                or dense.size != 1024
                or dense.distance != models.Distance.COSINE
                or sparse is None
                or sparse.modifier != models.Modifier.IDF
            ):
                raise ValueError(
                    f"Qdrant collection {self.collection_name!r} has an incompatible schema."
                )

        for field in ("user_id", "course_id", "doc_id", "doc_type", "parent_id"):
            self.client.create_payload_index(
                collection_name=self.collection_name,
                field_name=field,
                field_schema=models.PayloadSchemaType.KEYWORD,
                wait=True,
            )
        self.client.create_payload_index(
            collection_name=self.collection_name,
            field_name="is_shared",
            field_schema=models.PayloadSchemaType.BOOL,
            wait=True,
        )

    def upsert_document(
        self,
        *,
        document_id: str,
        payloads: list[dict[str, Any]],
        encoded_hybrid: tuple[list[list[float]], list[dict[int, float]]],
    ) -> int:
        dense_vectors, sparse_vectors = encoded_hybrid
        if len(payloads) != len(dense_vectors) or len(payloads) != len(sparse_vectors):
            raise ValueError("Qdrant payloads and encoded vectors must align")

        models = self.models
        document_filter = models.Filter(
            must=[
                models.FieldCondition(
                    key="doc_id",
                    match=models.MatchValue(value=document_id),
                )
            ]
        )
        self.client.delete(
            collection_name=self.collection_name,
            points_selector=models.FilterSelector(filter=document_filter),
            wait=True,
        )

        points = []
        for chunk_order, (payload, dense, sparse) in enumerate(
            zip(payloads, dense_vectors, sparse_vectors)
        ):
            indices = sorted(int(token_id) for token_id in sparse)
            point_vectors = {
                "dense": dense,
                "sparse": models.SparseVector(
                    indices=indices,
                    values=[float(sparse[token_id]) for token_id in indices],
                ),
            }
            points.append(
                models.PointStruct(
                    id=str(uuid5(NAMESPACE_URL, f"vylix:{document_id}:{chunk_order}")),
                    vector=point_vectors,
                    payload=payload,
                )
            )

        for start in range(0, len(points), self.upsert_batch_size):
            self.client.upsert(
                collection_name=self.collection_name,
                points=points[start : start + self.upsert_batch_size],
                wait=True,
            )
        return len(points)

    def delete_document(self, document_id: str) -> None:
        self.client.delete(
            collection_name=self.collection_name,
            points_selector=self.models.FilterSelector(
                filter=self.models.Filter(
                    must=[
                        self.models.FieldCondition(
                            key="doc_id",
                            match=self.models.MatchValue(value=document_id),
                        )
                    ]
                )
            ),
            wait=True,
        )

    def query(
        self,
        text: str,
        *,
        user_id: str | None,
        course_id: str | None = None,
        doc_type: str | None = None,
        document_id: str | None = None,
    ) -> list[dict[str, Any]]:
        if not user_id:
            return []

        dense_vectors, sparse_vectors = self.embedding_function.embed_hybrid([text])
        dense_query = dense_vectors[0]
        sparse_query = sparse_vectors[0]
        sparse_indices = sorted(int(token_id) for token_id in sparse_query)
        models = self.models
        query_filter = self._query_filter(
            user_id=user_id,
            course_id=course_id,
            doc_type=doc_type,
            document_id=document_id,
        )
        response = self.client.query_points(
            collection_name=self.collection_name,
            prefetch=[
                models.Prefetch(
                    query=dense_query,
                    using="dense",
                    limit=QDRANT_PREFETCH_LIMIT,
                    filter=query_filter,
                ),
                models.Prefetch(
                    query=models.SparseVector(
                        indices=sparse_indices,
                        values=[float(sparse_query[token_id]) for token_id in sparse_indices],
                    ),
                    using="sparse",
                    limit=QDRANT_PREFETCH_LIMIT,
                    filter=query_filter,
                ),
            ],
            query=models.FusionQuery(fusion=models.Fusion.RRF),
            limit=QDRANT_PREFETCH_LIMIT,
            with_payload=True,
        )
        candidates = list(response.points)
        if not candidates:
            return []

        rerank_inputs = [text]
        rerank_inputs.extend(
            str((point.payload or {}).get("raw_chunk_text", ""))
            for point in candidates
        )
        query_vectors, *document_vectors = self.embedding_function.embed_colbert(
            rerank_inputs
        )
        reranked = [
            (
                point,
                self._colbert_score(query_vectors, document_vectors),
            )
            for point, document_vectors in zip(candidates, document_vectors)
        ]
        reranked.sort(key=lambda item: item[1], reverse=True)
        scored = [
            {
                "id": str(point.id),
                "payload": point.payload or {},
                "score": score,
            }
            for point, score in reranked[:QDRANT_RERANK_LIMIT]
        ]
        return self._auto_merge(scored)

    def _query_filter(
        self,
        *,
        user_id: str,
        course_id: str | None,
        doc_type: str | None,
        document_id: str | None,
    ) -> Any:
        models = self.models
        must = []
        if doc_type:
            must.append(
                models.FieldCondition(
                    key="doc_type",
                    match=models.MatchValue(value=doc_type),
                )
            )
        if document_id:
            must.append(
                models.FieldCondition(
                    key="doc_id",
                    match=models.MatchValue(value=document_id),
                )
            )

        user_condition = models.FieldCondition(
            key="user_id",
            match=models.MatchValue(value=user_id),
        )
        if course_id:
            course_condition = models.FieldCondition(
                key="course_id",
                match=models.MatchValue(value=course_id),
            )
            shared_condition = models.FieldCondition(
                key="is_shared",
                match=models.MatchValue(value=True),
            )
            should = [
                models.Filter(must=[user_condition, course_condition]),
                models.Filter(must=[shared_condition, course_condition]),
            ]
        else:
            should = [user_condition]

        return models.Filter(must=must, should=should)

    def _auto_merge(self, scored: list[dict[str, Any]]) -> list[dict[str, Any]]:
        siblings: dict[tuple[str, str], list[int]] = {}
        for index, result in enumerate(scored):
            payload = result["payload"]
            parent_id = payload.get("parent_id")
            document_id = payload.get("doc_id")
            if parent_id and document_id:
                siblings.setdefault((str(document_id), str(parent_id)), []).append(index)

        merged: list[dict[str, Any]] = []
        consumed: set[int] = set()
        for index, result in enumerate(scored):
            if index in consumed:
                continue
            payload = result["payload"]
            group_key = (
                str(payload.get("doc_id", "")),
                str(payload.get("parent_id", "")),
            )
            sibling_indices = siblings.get(group_key, [])
            parent_text = str(payload.get("parent_text") or "")
            parent_token_count = payload.get("parent_token_count")
            if parent_token_count is None and parent_text:
                parent_token_count = count_bge_tokens(parent_text)

            if (
                len(sibling_indices) >= 2
                and parent_text
                and int(parent_token_count) <= MAX_MERGED_PARENT_TOKENS
            ):
                siblings_in_rank = [scored[sibling] for sibling in sibling_indices]
                merged_payload = dict(payload)
                merged_payload.update(
                    {
                        "raw_chunk_text": parent_text,
                        "page_start": min(
                            int(item["payload"].get("page_start") or 0)
                            for item in siblings_in_rank
                        ),
                        "page_end": max(
                            int(item["payload"].get("page_end") or 0)
                            for item in siblings_in_rank
                        ),
                        "chunk_order": min(
                            int(item["payload"].get("chunk_order") or 0)
                            for item in siblings_in_rank
                        ),
                    }
                )
                merged.append(
                    {
                        "id": str(payload.get("parent_id")),
                        "payload": merged_payload,
                        "score": max(item["score"] for item in siblings_in_rank),
                    }
                )
                consumed.update(sibling_indices)
            else:
                merged.append(result)
                consumed.add(index)
        return merged

    @staticmethod
    def _colbert_score(query_vectors: Any, document_vectors: Any) -> float:
        from app.services.bge_m3 import colbert_maxsim

        return colbert_maxsim(query_vectors, document_vectors)
