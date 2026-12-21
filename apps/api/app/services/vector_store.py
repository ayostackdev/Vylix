from __future__ import annotations

import json
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from app.core.config import get_settings
from app.core.postgres import get_connection
from app.services.bge_m3 import colbert_maxsim, sparse_cosine
from app.services.embeddings import (
    HashingEmbeddingFunction,
    get_embedding_function,
)
from app.services.qdrant_hybrid import QdrantHybridStore

try:
    import chromadb
except ImportError:  # pragma: no cover - optional dependency
    chromadb = None

logger = logging.getLogger(__name__)
settings = get_settings()


@dataclass(slots=True)
class SearchResult:
    id: str
    document_id: str
    source_name: str
    chunk_index: int
    text: str
    score: float
    page_number: int | None = None
    snippet: str = ""
    section_path: str | None = None
    parent_id: str | None = None
    page_start: int | None = None
    page_end: int | None = None
    doc_type: str = "document"


def _vector_literal(vector: list[float]) -> str:
    """Render a float list in pgvector's bracket-literal syntax (``[0.1, 0.2, ...]``)."""
    return "[" + ",".join(repr(float(x)) for x in vector) + "]"


_SCOPE_SYNC = """
UPDATE material_chunks mc
SET course_id = c.id,
    university_id = col.university_id
FROM materials m
JOIN topics t ON t.id = m.topic_id
JOIN courses c ON c.id = t.course_id
LEFT JOIN departments d ON d.id = c.department_id
LEFT JOIN colleges col ON col.id = d.college_id
WHERE mc.document_id = m.id::text AND mc.document_id = %s
"""


class PgVectorBackend:
    """pgvector-backed chunk store used for real semantic search.

    When the configured embedding provider supports sparse weights (BGE-M3),
    retrieval is hybrid: a scoped dense candidate pass feeds a Python
    dense+sparse re-rank so exact keyword matches (``MTH101``) and conceptual
    matches are fused without requiring ``pgvectorscale`` sparsevec indexing.
    """

    def __init__(self, embedding_function: Any | None = None) -> None:
        self.embedding_function = embedding_function or get_embedding_function()

    def _supports_sparse(self) -> bool:
        return bool(getattr(self.embedding_function, "supports_sparse", False))

    def _supports_colbert(self) -> bool:
        return bool(getattr(self.embedding_function, "supports_colbert", False))

    def _embed_hybrid(
        self, texts: list[str]
    ) -> tuple[list[list[float]], list[dict[int, float]] | None]:
        embed_hybrid = getattr(self.embedding_function, "embed_hybrid", None)
        if self._supports_sparse() and callable(embed_hybrid):
            dense, sparse = embed_hybrid(texts)
            return dense, sparse
        dense = self.embedding_function.embed_documents(texts)
        if self._supports_sparse():
            return dense, self.embedding_function.embed_sparse(texts)
        return dense, None

    def _run_scope_sync(self, document_id: str, cursor: Any) -> None:
        cursor.execute(_SCOPE_SYNC, (document_id,))
        if cursor.rowcount == 0:
            logger.warning(
                "Chunks for document %s have no course scope (no matching "
                "material row); they will be invisible to institution-scoped "
                "retrieval.",
                document_id,
            )

    def upsert_document(
        self,
        document_id: str,
        source_name: str,
        chunks: list[str],
        metadata: dict[str, Any] | None = None,
    ) -> int:
        del metadata
        vectors, sparse = self._embed_hybrid(chunks)
        sparse_weights: list[str] | None = None
        if sparse is not None:
            sparse_weights = [
                json.dumps({str(token): float(weight) for token, weight in weights.items()})
                for weights in sparse
            ]
        rows = [
            (
                document_id,
                source_name,
                index,
                chunk,
                _vector_literal(vector),
                sparse_weights[index] if sparse_weights else "{}",
            )
            for index, (chunk, vector) in enumerate(zip(chunks, vectors))
        ]
        with get_connection() as conn, conn.cursor() as cursor:
            cursor.execute("DELETE FROM material_chunks WHERE document_id = %s", (document_id,))
            cursor.executemany(
                """
                INSERT INTO material_chunks
                    (document_id, source_name, chunk_index, content, embedding, sparse_weights)
                VALUES (%s, %s, %s, %s, %s::vector, %s::jsonb)
                """,
                rows,
            )
            if document_id:
                self._run_scope_sync(document_id, cursor)
            conn.commit()
        return len(rows)

    def upsert_hierarchical_document(
        self,
        document_id: str,
        source_name: str,
        parents: list[str],
        children_by_parent: list[list[str]],
        metadata: dict[str, Any] | None = None,
        parent_page_numbers: Sequence[int | None] | None = None,
        embedding_texts_by_parent: list[list[str]] | None = None,
        child_page_numbers_by_parent: Sequence[Sequence[int | None]] | None = None,
        encoded_hybrid: tuple[
            list[list[float]], list[dict[int, float]]
        ] | None = None,
        parent_section_paths: list[str] | None = None,
    ) -> int:
        """Store parent windows (raw, unembedded) plus embedded child windows.

        Children are embedded and linked to their parent row via ``parent_id``
        so retrieval can match the small child but answer with the full parent
        context.
        """
        if len(parents) != len(children_by_parent):
            raise ValueError("parents and children_by_parent must align")
        if parent_page_numbers is None:
            parent_page_numbers = [None] * len(parents)
        if len(parent_page_numbers) != len(parents):
            raise ValueError("parent_page_numbers must align with parents")
        if parent_section_paths is None:
            parent_section_paths = ["Document"] * len(parents)
        if len(parent_section_paths) != len(parents):
            raise ValueError("parent_section_paths must align with parents")
        doc_type = str((metadata or {}).get("doc_type") or "document")
        if child_page_numbers_by_parent is None:
            child_page_numbers = [
                [parent_page_numbers[index]] * len(group)
                for index, group in enumerate(children_by_parent)
            ]
        else:
            if len(child_page_numbers_by_parent) != len(children_by_parent):
                raise ValueError("child_page_numbers_by_parent must align with children")
            if any(
                len(raw_group) != len(page_group)
                for raw_group, page_group in zip(
                    children_by_parent, child_page_numbers_by_parent
                )
            ):
                raise ValueError("child page groups must align with child groups")
            child_page_numbers = child_page_numbers_by_parent
        child_texts = [child for group in children_by_parent for child in group]
        if embedding_texts_by_parent is None:
            embedding_texts = child_texts
        else:
            if len(embedding_texts_by_parent) != len(children_by_parent):
                raise ValueError("embedding_texts_by_parent must align with children")
            for raw_group, embedding_group in zip(
                children_by_parent, embedding_texts_by_parent
            ):
                if len(raw_group) != len(embedding_group):
                    raise ValueError("embedding text groups must align with child groups")
            embedding_texts = [
                text for group in embedding_texts_by_parent for text in group
            ]

        if encoded_hybrid is None:
            vectors, sparse = self._embed_hybrid(embedding_texts)
        else:
            vectors, sparse = encoded_hybrid
            if len(vectors) != len(child_texts) or len(sparse) != len(child_texts):
                raise ValueError("encoded vectors must align with child chunks")
        sparse_weights: list[str] | None = None
        if sparse is not None:
            sparse_weights = [
                json.dumps({str(token): float(weight) for token, weight in weights.items()})
                for weights in sparse
            ]

        with get_connection() as conn, conn.cursor() as cursor:
            cursor.execute("DELETE FROM material_chunks WHERE document_id = %s", (document_id,))
            cursor.execute("DELETE FROM material_parents WHERE document_id = %s", (document_id,))

            parent_ids: list[Any] = []
            for parent_index, parent_text in enumerate(parents):
                cursor.execute(
                    """
                    INSERT INTO material_parents
                        (document_id, source_name, parent_index, content, page_number,
                         section_path, doc_type)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    RETURNING id
                    """,
                    (
                        document_id,
                        source_name,
                        parent_index,
                        parent_text,
                        parent_page_numbers[parent_index],
                        parent_section_paths[parent_index],
                        doc_type,
                    ),
                )
                row = cursor.fetchone()
                parent_ids.append(row["id"] if row else None)

            rows = []
            global_index = 0
            for group_index, group in enumerate(children_by_parent):
                for child_index, chunk in enumerate(group):
                    rows.append(
                        (
                            document_id,
                            source_name,
                            global_index,
                            chunk,
                            _vector_literal(vectors[global_index]),
                            sparse_weights[global_index] if sparse_weights else "{}",
                            parent_ids[group_index],
                            child_page_numbers[group_index][child_index],
                        )
                    )
                    global_index += 1
            cursor.executemany(
                """
                INSERT INTO material_chunks
                    (document_id, source_name, chunk_index, content, embedding,
                     sparse_weights, parent_id, page_number)
                VALUES (%s, %s, %s, %s, %s::vector, %s::jsonb, %s, %s)
                """,
                rows,
            )
            if document_id:
                self._run_scope_sync(document_id, cursor)
            conn.commit()
        return len(child_texts)

    def query(
        self,
        text: str,
        top_k: int = 5,
        course_id: str | None = None,
        document_id: str | None = None,
        university_id: str | None = None,
        enable_colbert: bool | None = None,
    ) -> list[SearchResult]:
        embed_hybrid = getattr(self.embedding_function, "embed_hybrid", None)
        if self._supports_sparse() and callable(embed_hybrid):
            vectors, sparse_vectors = embed_hybrid([text])
            vector = vectors[0]
            sparse: dict[int, float] | None = sparse_vectors[0]
        else:
            vector = self.embedding_function.embed_query(text)
            sparse = (
                self.embedding_function.embed_sparse([text])[0]
                if self._supports_sparse()
                else None
            )

        candidate_count = max(top_k, settings.embedding_candidate_count)
        with get_connection() as conn, conn.cursor() as cursor:
            cursor.execute(
                """
                SELECT mc.id, mc.document_id, mc.source_name, mc.chunk_index,
                       mc.parent_id,
                       mc.page_number,
                       mc.content, mc.sparse_weights, mp.content AS parent_content,
                       mp.section_path, mp.doc_type,
                       1 - (mc.embedding <=> %s::vector) AS similarity
                FROM material_chunks mc
                LEFT JOIN material_parents mp ON mp.id = mc.parent_id
                WHERE mc.embedding IS NOT NULL
                  AND (%s::text IS NULL OR mc.document_id = %s)
                  AND (%s::uuid IS NULL OR mc.course_id = %s)
                  AND (%s::uuid IS NULL
                       OR mc.university_id = %s::uuid
                       OR mc.university_id IS NULL)
                ORDER BY mc.embedding <=> %s::vector
                LIMIT %s
                """,
                (
                    _vector_literal(vector),
                    document_id,
                    document_id,
                    course_id,
                    course_id,
                    university_id,
                    university_id,
                    _vector_literal(vector),
                    candidate_count,
                ),
            )
            rows = cursor.fetchall()

        dense_weight = float(settings.embedding_dense_weight)
        sparse_weight = 1.0 - dense_weight
        scored = []
        for row in rows:
            similarity = float(row["similarity"])
            if sparse is not None and row.get("sparse_weights"):
                document_sparse = {
                    int(token): float(weight)
                    for token, weight in row["sparse_weights"].items()
                }
                score = dense_weight * similarity + sparse_weight * sparse_cosine(
                    sparse, document_sparse
                )
            else:
                score = similarity
            scored.append((score, row))

        scored.sort(key=lambda item: item[0], reverse=True)

        # Optional ColBERT late-interaction rerank: re-encode the top candidates
        # (child chunks, not parents) plus the query in one batched forward pass
        # and blend the token-level MaxSim score with the hybrid score. This adds
        # no storage because only the handful of candidate texts are encoded at
        # query time. The caller can force it on/off (used to gate the extra
        # CPU/quality cost to the Pro tier); None defers to config + provider.
        colbert_enabled = float(settings.embedding_colbert_weight) > 0.0 and self._supports_colbert()
        colbert_enabled = colbert_enabled if enable_colbert is None else enable_colbert
        if colbert_enabled:
            scored = self._colbert_rerank(text, scored, top_k)

        results: list[SearchResult] = []
        for score, row in scored[:top_k]:
            context = row.get("parent_content") or row["content"]
            results.append(
                SearchResult(
                    id=str(row["id"]),
                    document_id=str(row["document_id"]),
                    source_name=str(row["source_name"]),
                    chunk_index=int(row["chunk_index"]),
                    text=str(context),
                    score=score,
                    page_number=(
                        int(row["page_number"]) if row.get("page_number") is not None else None
                    ),
                    snippet=str(row["content"]),
                    parent_id=(
                        str(row["parent_id"])
                        if row.get("parent_id") is not None
                        else None
                    ),
                    page_start=(
                        int(row["page_number"])
                        if row.get("page_number") is not None
                        else None
                    ),
                    section_path=row.get("section_path") or "Document",
                    doc_type=row.get("doc_type") or "document",
                )
            )
        return results

    def _colbert_rerank(
        self,
        text: str,
        scored: list[tuple[float, dict[str, Any]]],
        top_k: int,
    ) -> list[tuple[float, dict[str, Any]]]:
        """Blend ColBERT MaxSim into the top candidates' hybrid scores.

        ``scored`` is ``[(hybrid_score, row), ...]`` already sorted descending.
        The ``row`` entries come from the candidate SQL and must carry a
        ``content`` key (the embedded child text). Vectors are computed on the
        fly for the query plus the top ``embedding_rerank_candidates`` rows only,
        so nothing is stored in the database.
        """
        colbert_weight = float(settings.embedding_colbert_weight)
        rerank_count = max(top_k, int(settings.embedding_rerank_candidates))
        pool = scored[:rerank_count]
        if not pool:
            return scored

        query_vecs, *document_vecs = self.embedding_function.embed_colbert(
            [text] + [item[1]["content"] for item in pool]
        )
        reranked = []
        for (hybrid_score, row), document_vec in zip(pool, document_vecs):
            maxsim = colbert_maxsim(query_vecs, document_vec)
            reranked.append(
                (colbert_weight * maxsim + (1.0 - colbert_weight) * hybrid_score, row)
            )
        reranked.sort(key=lambda item: item[0], reverse=True)
        return reranked

    def delete_document(self, document_id: str) -> None:
        with get_connection() as conn, conn.cursor() as cursor:
            cursor.execute("DELETE FROM material_chunks WHERE document_id = %s", (document_id,))
            cursor.execute("DELETE FROM material_parents WHERE document_id = %s", (document_id,))
            conn.commit()


def _chroma_where(
    course_id: str | None,
    document_id: str | None,
    university_id: str | None = None,
) -> dict[str, Any] | None:
    clauses: list[dict[str, Any]] = []
    if course_id:
        clauses.append({"course_id": course_id})
    if document_id:
        clauses.append({"document_id": document_id})
    if university_id:
        clauses.append({"university_id": university_id})
    if not clauses:
        return None
    return clauses[0] if len(clauses) == 1 else {"$and": clauses}


class VectorStore:
    """Chunk vector store with a pgvector primary backend and ChromaDB fallback.

    Backend selection follows ``VECTOR_STORE_BACKEND``:

    * ``pgvector`` (or ``auto`` with ``GEMINI_API_KEY`` set) stores embeddings in the
      ``material_chunks`` Postgres table via HNSW search.
    * ``chromadb`` (or ``auto`` without a Gemini key) keeps the legacy local ChromaDB
      collection, using hashing embeddings.
    * If the pgvector migration hasn't been applied, any pgvector call fails cleanly and
      queries/upserts fall back to ChromaDB so nothing breaks.
    """

    def __init__(
        self,
        persist_directory: str | Path = "./tmp/chromadb",
        collection_name: str = "vylix_documents",
        backend: str | None = None,
        embedding_function: Any | None = None,
    ) -> None:
        self.embedding_function = embedding_function or HashingEmbeddingFunction()
        self.persist_directory = Path(persist_directory)
        self.collection_name = collection_name
        self._fallback_records: list[dict[str, Any]] = []
        self._client = None
        self._collection = None
        self._pg_backend: PgVectorBackend | None = None
        self._qdrant_backend: QdrantHybridStore | None = None

        selected = (backend or settings.vector_store_backend or "auto").lower()
        if selected not in ("auto", "pgvector", "chromadb"):
            logger.warning("Unknown VECTOR_STORE_BACKEND %r; using 'auto'.", selected)
            selected = "auto"

        provider_embedding = embedding_function or get_embedding_function()
        self._provider_embedding = provider_embedding
        provider_dims = int(
            getattr(provider_embedding, "dimensions", None) or settings.embedding_dimensions
        )
        use_pgvector = not isinstance(provider_embedding, HashingEmbeddingFunction)
        if use_pgvector and provider_dims != settings.embedding_dimensions:
            logger.warning(
                "Embedding provider %s emits %d-dim vectors but pgvector expects %d "
                "(EMBEDDING_DIMENSIONS); falling back to ChromaDB.",
                provider_embedding.name(),
                provider_dims,
                settings.embedding_dimensions,
            )
            use_pgvector = False
        if selected == "pgvector":
            if use_pgvector:
                self._pg_backend = PgVectorBackend(embedding_function=provider_embedding)
                logger.info(
                    "Vector store: pgvector (%s)",
                    self._pg_backend.embedding_function.name(),
                )
            else:
                logger.warning(
                    "pgvector backend requested but no real embedding provider is "
                    "available (no GEMINI_API_KEY and no FlagEmbedding); using ChromaDB.",
                )
        elif selected == "auto" and use_pgvector:
            self._pg_backend = PgVectorBackend(embedding_function=provider_embedding)
            logger.info(
                "Vector store: pgvector (%s)",
                self._pg_backend.embedding_function.name(),
            )

        if settings.qdrant_reads_enabled and not settings.qdrant_enabled:
            raise ValueError("QDRANT_READS_ENABLED requires QDRANT_ENABLED=true.")
        if settings.qdrant_shadow_queries_enabled and not settings.qdrant_enabled:
            raise ValueError(
                "QDRANT_SHADOW_QUERIES_ENABLED requires QDRANT_ENABLED=true."
            )
        if settings.qdrant_enabled:
            self._qdrant_backend = QdrantHybridStore(
                url=settings.qdrant_url,
                api_key=settings.qdrant_api_key,
                collection_name=settings.qdrant_collection,
                embedding_function=provider_embedding,
                upsert_batch_size=settings.qdrant_upsert_batch_size,
            )

        if self._pg_backend is None:
            logger.info("Vector store: ChromaDB (%s)", self.embedding_function.name())
        self._init_chroma()

    def _init_chroma(self) -> None:
        if chromadb is None:
            return
        self.persist_directory.mkdir(parents=True, exist_ok=True)
        self._client = chromadb.PersistentClient(path=str(self.persist_directory))
        self._collection = self._client.get_or_create_collection(
            name=self.collection_name,
            embedding_function=self.embedding_function,
        )

    def upsert_document(
        self,
        document_id: str,
        source_name: str,
        chunks: list[str],
        metadata: dict[str, Any] | None = None,
    ) -> int:
        if self._pg_backend is not None:
            try:
                return self._pg_backend.upsert_document(
                    document_id, source_name, chunks, metadata or {}
                )
            except Exception:
                logger.exception(
                    "pgvector upsert failed for %s; falling back to ChromaDB", document_id
                )
        return self._chroma_upsert(document_id, source_name, chunks, metadata or {})

    def upsert_hierarchical_document(
        self,
        document_id: str,
        source_name: str,
        parents: list[str],
        children_by_parent: list[list[str]],
        metadata: dict[str, Any] | None = None,
        parent_page_numbers: Sequence[int | None] | None = None,
        embedding_texts_by_parent: list[list[str]] | None = None,
        child_page_numbers_by_parent: Sequence[Sequence[int | None]] | None = None,
        qdrant_payloads_by_parent: list[list[dict[str, Any]]] | None = None,
        parent_section_paths: list[str] | None = None,
    ) -> int:
        """Dual-write hierarchical chunks to Qdrant and the existing vector store."""
        if len(parents) != len(children_by_parent):
            raise ValueError("parents and children_by_parent must align")
        if parent_page_numbers is not None and len(parent_page_numbers) != len(parents):
            raise ValueError("parent_page_numbers must align with parents")
        if parent_section_paths is not None and len(parent_section_paths) != len(parents):
            raise ValueError("parent_section_paths must align with parents")
        if embedding_texts_by_parent is not None:
            if len(embedding_texts_by_parent) != len(children_by_parent):
                raise ValueError("embedding_texts_by_parent must align with children")
            if any(
                len(raw_group) != len(embedding_group)
                for raw_group, embedding_group in zip(
                    children_by_parent, embedding_texts_by_parent
                )
            ):
                raise ValueError("embedding text groups must align with child groups")
        if child_page_numbers_by_parent is not None:
            if len(child_page_numbers_by_parent) != len(children_by_parent):
                raise ValueError("child_page_numbers_by_parent must align with children")
            if any(
                len(raw_group) != len(page_group)
                for raw_group, page_group in zip(
                    children_by_parent, child_page_numbers_by_parent
                )
            ):
                raise ValueError("child page groups must align with child groups")
        if qdrant_payloads_by_parent is not None:
            if len(qdrant_payloads_by_parent) != len(children_by_parent):
                raise ValueError("qdrant_payloads_by_parent must align with children")
            if any(
                len(raw_group) != len(payload_group)
                for raw_group, payload_group in zip(
                    children_by_parent, qdrant_payloads_by_parent
                )
            ):
                raise ValueError("Qdrant payload groups must align with child groups")

        child_texts = [child for group in children_by_parent for child in group]
        embedding_texts = (
            [text for group in embedding_texts_by_parent for text in group]
            if embedding_texts_by_parent is not None
            else child_texts
        )
        encoded_hybrid: tuple[
            list[list[float]], list[dict[int, float]]
        ] | None = None
        if self._qdrant_backend is not None and child_texts:
            embed_hybrid = getattr(self._provider_embedding, "embed_hybrid", None)
            if not callable(embed_hybrid):
                raise RuntimeError(
                    "The enabled Qdrant sidecar requires a BGE-M3 hybrid encoder."
                )
            encoded_hybrid = embed_hybrid(embedding_texts)

        stored_count: int
        use_chroma = self._pg_backend is None
        if self._pg_backend is not None:
            try:
                stored_count = self._pg_backend.upsert_hierarchical_document(
                    document_id,
                    source_name,
                    parents,
                    children_by_parent,
                    metadata or {},
                    parent_page_numbers=parent_page_numbers,
                    parent_section_paths=parent_section_paths,
                    embedding_texts_by_parent=embedding_texts_by_parent,
                    child_page_numbers_by_parent=child_page_numbers_by_parent,
                    encoded_hybrid=encoded_hybrid,
                )
            except Exception:
                logger.exception(
                    "pgvector hierarchical upsert failed for %s; falling back to ChromaDB",
                    document_id,
                )
                use_chroma = True
        if use_chroma:
            child_page_numbers = child_page_numbers_by_parent
            if child_page_numbers is not None:
                child_page_numbers = [
                    page_number
                    for group in child_page_numbers
                    for page_number in group
                ]
            elif parent_page_numbers is not None:
                child_page_numbers = [
                    page_number
                    for page_number, group in zip(
                        parent_page_numbers, children_by_parent
                    )
                    for _ in group
                ]
            stored_count = self._chroma_upsert(
                document_id,
                source_name,
                child_texts,
                metadata or {},
                chunk_page_numbers=child_page_numbers,
                embedding_texts=(
                    embedding_texts if embedding_texts_by_parent is not None else None
                ),
            )

        if self._qdrant_backend is not None and child_texts:
            if qdrant_payloads_by_parent is None:
                logger.warning(
                    "Skipping Qdrant upsert for %s: chunk payload metadata is missing.",
                    document_id,
                )
            else:
                try:
                    if encoded_hybrid is None:
                        raise RuntimeError(
                            "Qdrant upsert has no BGE-M3 hybrid vectors."
                        )
                    self._qdrant_backend.upsert_document(
                        document_id=document_id,
                        payloads=[
                            payload
                            for group in qdrant_payloads_by_parent
                            for payload in group
                        ],
                        encoded_hybrid=encoded_hybrid,
                    )
                except Exception:
                    logger.exception(
                        "Qdrant sidecar upsert failed for %s; existing vector store remains active.",
                        document_id,
                    )
        return stored_count

    def _chroma_upsert(
        self,
        document_id: str,
        source_name: str,
        chunks: list[str],
        metadata: dict[str, Any],
        chunk_page_numbers: list[int | None] | None = None,
        embedding_texts: list[str] | None = None,
    ) -> int:
        if chunk_page_numbers is not None and len(chunk_page_numbers) != len(chunks):
            raise ValueError("chunk_page_numbers must align with chunks")
        if embedding_texts is not None and len(embedding_texts) != len(chunks):
            raise ValueError("embedding_texts must align with chunks")
        chunk_ids = [f"{document_id}-{index}" for index in range(len(chunks))]
        if self._collection is not None:
            upsert_kwargs: dict[str, Any] = {}
            if embedding_texts is not None:
                upsert_kwargs["embeddings"] = self.embedding_function(embedding_texts)
            self._collection.upsert(
                ids=chunk_ids,
                documents=chunks,
                metadatas=[
                    {
                        "document_id": document_id,
                        "source_name": source_name,
                        "chunk_index": index,
                        **(
                            {"page_number": chunk_page_numbers[index]}
                            if (
                                chunk_page_numbers is not None
                                and chunk_page_numbers[index] is not None
                            )
                            else {}
                        ),
                        **metadata,
                    }
                    for index in range(len(chunks))
                ],
                **upsert_kwargs,
            )
        else:
            self._fallback_records.extend(
                {
                    "id": chunk_ids[index],
                    "document_id": document_id,
                    "source_name": source_name,
                    "chunk_index": index,
                    "text": chunk,
                    "embedding_text": (
                        embedding_texts[index]
                        if embedding_texts is not None
                        else chunk
                    ),
                    "metadata": metadata,
                    "page_number": (
                        chunk_page_numbers[index]
                        if chunk_page_numbers is not None
                        else None
                    ),
                }
                for index, chunk in enumerate(chunks)
            )
        return len(chunks)

    def query(
        self,
        text: str,
        top_k: int = 5,
        course_id: str | None = None,
        document_id: str | None = None,
        university_id: str | None = None,
        enable_colbert: bool | None = None,
        user_id: str | None = None,
        doc_type: str | None = None,
    ) -> list[SearchResult]:
        if self._qdrant_backend is not None and user_id:
            if settings.qdrant_reads_enabled:
                try:
                    qdrant_results = self._qdrant_results(
                        text,
                        top_k=top_k,
                        user_id=user_id,
                        course_id=course_id,
                        doc_type=doc_type,
                        document_id=document_id,
                    )
                    if qdrant_results:
                        return qdrant_results
                    logger.info(
                        "Qdrant returned no results for user-scoped query; falling back."
                    )
                except Exception:
                    logger.exception(
                        "Qdrant hybrid query failed; falling back to pgvector."
                    )
            elif settings.qdrant_shadow_queries_enabled:
                try:
                    shadow_results = self._qdrant_backend.query(
                        text,
                        user_id=user_id,
                        course_id=course_id,
                        doc_type=doc_type,
                        document_id=document_id,
                    )
                    logger.info(
                        "Qdrant shadow query returned %d results for user-scoped query.",
                        len(shadow_results),
                    )
                except Exception:
                    logger.exception("Qdrant shadow query failed.")

        if self._pg_backend is not None:
            try:
                return self._pg_backend.query(
                    text,
                    top_k=top_k,
                    course_id=course_id,
                    document_id=document_id,
                    university_id=university_id,
                    enable_colbert=enable_colbert,
                )
            except Exception:
                logger.exception("pgvector query failed; falling back to ChromaDB")
        return self._chroma_query(
            text,
            top_k,
            course_id=course_id,
            document_id=document_id,
            university_id=university_id,
        )

    def _qdrant_results(
        self,
        text: str,
        *,
        top_k: int,
        user_id: str,
        course_id: str | None,
        doc_type: str | None,
        document_id: str | None,
    ) -> list[SearchResult]:
        if self._qdrant_backend is None:
            return []
        results = self._qdrant_backend.query(
            text,
            user_id=user_id,
            course_id=course_id,
            doc_type=doc_type,
            document_id=document_id,
        )
        return [
            SearchResult(
                id=result["id"],
                document_id=str(result["payload"].get("doc_id", "")),
                source_name=str(result["payload"].get("doc_title", "")),
                chunk_index=int(result["payload"].get("chunk_order", 0)),
                text=str(result["payload"].get("raw_chunk_text", "")),
                score=float(result["score"]),
                page_number=(
                    int(result["payload"]["page_start"])
                    if result["payload"].get("page_start") is not None
                    else None
                ),
                snippet=str(result["payload"].get("raw_chunk_text", "")),
                section_path=result["payload"].get("section_path"),
                parent_id=result["payload"].get("parent_id"),
                page_start=(
                    int(result["payload"]["page_start"])
                    if result["payload"].get("page_start") is not None
                    else None
                ),
                page_end=(
                    int(result["payload"]["page_end"])
                    if result["payload"].get("page_end") is not None
                    else None
                ),
                doc_type=str(result["payload"].get("doc_type") or "document"),
            )
            for result in results[:top_k]
        ]

    def _chroma_query(
        self,
        text: str,
        top_k: int,
        course_id: str | None = None,
        document_id: str | None = None,
        university_id: str | None = None,
    ) -> list[SearchResult]:
        if self._collection is not None:
            result = self._collection.query(
                query_texts=[text],
                n_results=top_k,
                include=["documents", "metadatas", "distances"],
                where=_chroma_where(course_id, document_id, university_id),
            )
            documents = result.get("documents", [[]])[0]
            metadatas = result.get("metadatas", [[]])[0]
            distances = result.get("distances", [[]])[0]
            search_results: list[SearchResult] = []
            for index, document in enumerate(documents):
                metadata = metadatas[index] or {}
                search_results.append(
                    SearchResult(
                        id=str(result.get("ids", [[]])[0][index]),
                        document_id=str(metadata.get("document_id", "")),
                        source_name=str(metadata.get("source_name", "")),
                        chunk_index=int(metadata.get("chunk_index", index)),
                        text=document,
                        score=float(1.0 - distances[index]) if distances else 0.0,
                        page_number=(
                            int(metadata["page_number"])
                            if metadata.get("page_number") is not None
                            else None
                        ),
                        snippet=document,
                    )
                )
            return search_results

        return self._fallback_query(text, top_k)

    def delete_document(self, document_id: str) -> None:
        """Remove all chunks for a document from every active backend."""
        if self._qdrant_backend is not None:
            try:
                self._qdrant_backend.delete_document(document_id)
            except Exception:
                logger.exception("Qdrant delete failed for %s", document_id)
        if self._pg_backend is not None:
            try:
                self._pg_backend.delete_document(document_id)
            except Exception:
                logger.exception("pgvector delete failed for %s", document_id)
        if self._collection is not None:
            try:
                self._collection.delete(where={"document_id": document_id})
            except Exception:
                logger.warning("ChromaDB delete failed for %s", document_id)
        else:
            self._fallback_records = [
                record
                for record in self._fallback_records
                if record["document_id"] != document_id
            ]

    def _fallback_query(self, text: str, top_k: int) -> list[SearchResult]:
        if not self._fallback_records:
            return []

        texts = [
            record.get("embedding_text", record["text"])
            for record in self._fallback_records
        ]
        matrix = self.embedding_function([text] + texts)
        query_vector = np.asarray(matrix[0], dtype=float)
        document_vectors = np.asarray(matrix[1:], dtype=float)
        similarities = document_vectors @ query_vector
        ranking = np.argsort(-similarities)[:top_k]

        results: list[SearchResult] = []
        for index in ranking:
            record = self._fallback_records[int(index)]
            results.append(
                SearchResult(
                    id=record["id"],
                    document_id=record["document_id"],
                    source_name=record["source_name"],
                    chunk_index=record["chunk_index"],
                    text=record["text"],
                    score=float(similarities[int(index)]),
                    page_number=record.get("page_number"),
                    snippet=record["text"],
                )
            )
        return results
