from __future__ import annotations

from types import SimpleNamespace

import fitz

import app.services.docling_parser as docling_parser
import app.services.vector_store as vector_store_module
from app.services.docling_parser import parse_with_docling
from app.services.post_parse_chunking import build_hierarchical_chunks
from app.services.rag import build_page_aware_hierarchical_chunks
from app.services.vector_store import PgVectorBackend


def _write_pdf(path, page_texts: list[str]) -> None:
    document = fitz.open()
    for text in page_texts:
        page = document.new_page()
        if text:
            page.insert_text((72, 72), text)
    document.save(path)
    document.close()


def test_fallback_parser_keeps_page_numbers_and_reports_empty_pages(tmp_path, monkeypatch):
    source = tmp_path / "two-pages.pdf"
    _write_pdf(source, ["First page evidence", ""])
    monkeypatch.setattr(docling_parser, "DocumentConverter", None)

    parsed = parse_with_docling(source)

    assert [(page.page_number, page.content.strip()) for page in parsed.pages] == [
        (1, "First page evidence"),
        (2, ""),
    ]
    assert parsed.metadata["quality"] == {
        "page_count": 2,
        "non_empty_page_count": 1,
        "empty_pages": [2],
        "page_coverage": 0.5,
    }


def test_docling_parser_exports_each_pdf_page(tmp_path, monkeypatch):
    source = tmp_path / "two-pages.pdf"
    _write_pdf(source, ["Fallback one", "Fallback two"])

    class FakeDocument:
        text = "whole document"

        def export_to_markdown(self, page_no=None):
            if page_no is None:
                return "whole markdown"
            return f"Docling page {page_no}"

    class FakeConverter:
        def convert(self, _source):
            return SimpleNamespace(document=FakeDocument())

    monkeypatch.setattr(docling_parser, "DocumentConverter", FakeConverter)

    parsed = parse_with_docling(source)

    assert [(page.page_number, page.content) for page in parsed.pages] == [
        (1, "Docling page 1"),
        (2, "Docling page 2"),
    ]
    assert parsed.metadata["parser"] == "docling"
    assert parsed.metadata["quality"]["page_coverage"] == 1.0


def test_page_aware_chunking_keeps_parents_within_source_pages():
    parents, children, page_numbers = build_page_aware_hierarchical_chunks(
        [(2, "Evidence on page two."), (5, "Evidence on page five."), (6, "  ")]
    )

    assert parents == ["Evidence on page two.", "Evidence on page five."]
    assert len(children) == 2
    assert page_numbers == [2, 5]


class _WhitespaceTokenizer:
    def encode(self, text: str, add_special_tokens: bool = False) -> list[int]:
        del add_special_tokens
        return list(range(len(text.split())))

    def __call__(
        self,
        text: str,
        add_special_tokens: bool = False,
        return_offsets_mapping: bool = False,
    ):
        del add_special_tokens
        assert return_offsets_mapping
        import re

        return {"offset_mapping": [match.span() for match in re.finditer(r"\S+", text)]}


def test_post_parse_chunking_stitches_unfinished_cross_page_paragraph():
    chunks = build_hierarchical_chunks(
        [(1, "The argument continues"), (2, "with its conclusion.")],
        tokenizer=_WhitespaceTokenizer(),
    )

    assert len(chunks.children) == 1
    assert chunks.children[0].raw_chunk_text == (
        "The argument continues with its conclusion."
    )


def test_post_parse_chunking_stitches_tables_with_matching_columns():
    chunks = build_hierarchical_chunks(
        [
            (1, "| Name | Value |\n| --- | --- |\n| A | 1 |"),
            (2, "| Name | Value |\n| --- | --- |\n| B | 2 |"),
        ],
        tokenizer=_WhitespaceTokenizer(),
    )

    assert len(chunks.children) == 1
    table = chunks.children[0].raw_chunk_text
    assert table.count("| Name | Value |") == 1
    assert "| A | 1 |" in table
    assert "| B | 2 |" in table


def test_post_parse_chunking_keeps_oversized_tables_and_math_atomic():
    table = "| " + " | ".join(f"cell{index}" for index in range(450)) + " |"
    equation = "$$\n" + " ".join(f"x{index}" for index in range(450)) + "\n$$"
    chunks = build_hierarchical_chunks(
        [(1, f"{table}\n\n{equation}")],
        tokenizer=_WhitespaceTokenizer(),
    )

    assert [child.raw_chunk_text for child in chunks.children] == [table, equation]


def test_post_parse_chunking_assigns_sequential_orders_and_parent_links():
    chunks = build_hierarchical_chunks(
        [(1, "# 1. Overview\nFirst fact.\n\n## 1.1 Detail\nSecond fact.")],
        course_code="PHY101",
        doc_type="lecture_notes",
        doc_title="Mechanics",
        tokenizer=_WhitespaceTokenizer(),
    )

    assert [child.chunk_order for child in chunks.children] == list(
        range(len(chunks.children))
    )
    assert all(0 <= child.parent_index < len(chunks.parents) for child in chunks.children)
    assert chunks.children[0].embedding_text.startswith(
        "Course: PHY101 | Type: lecture_notes | Title: Mechanics "
        "| Section: 1 Overview\n\n"
    )


class _FakeEmbedding:
    supports_sparse = True

    def __init__(self) -> None:
        self.embedded_texts: list[str] = []
        self.hybrid_calls = 0

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        self.embedded_texts = list(texts)
        return [[0.1, 0.2] for _ in texts]

    def embed_hybrid(
        self, texts: list[str]
    ) -> tuple[list[list[float]], list[dict[int, float]]]:
        self.hybrid_calls += 1
        self.embedded_texts = list(texts)
        return (
            [[0.1, 0.2] for _ in texts],
            [{7: 0.25} for _ in texts],
        )


class _FakeCursor:
    def __init__(self) -> None:
        self.parent_page_numbers: list[int | None] = []
        self.parent_section_paths: list[str] = []
        self.parent_doc_types: list[str] = []
        self.chunk_rows: list[tuple] = []
        self._next_id = 1
        self._last_id: int | None = None
        self.rowcount = 1

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None

    def execute(self, query: str, params=()) -> None:
        if "INSERT INTO material_parents" in query:
            self.parent_page_numbers.append(params[4])
            self.parent_section_paths.append(params[5])
            self.parent_doc_types.append(params[6])
            self._last_id = self._next_id
            self._next_id += 1

    def fetchone(self):
        return {"id": self._last_id}

    def executemany(self, _query: str, rows) -> None:
        self.chunk_rows = list(rows)


class _FakeConnection:
    def __init__(self, cursor: _FakeCursor) -> None:
        self._cursor = cursor

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None

    def cursor(self):
        return self._cursor

    def commit(self) -> None:
        pass


def test_pgvector_upsert_persists_page_on_parent_and_child(monkeypatch):
    cursor = _FakeCursor()
    embedding = _FakeEmbedding()
    monkeypatch.setattr(
        vector_store_module, "get_connection", lambda: _FakeConnection(cursor)
    )
    backend = PgVectorBackend(embedding_function=embedding)

    inserted = backend.upsert_hierarchical_document(
        "document-1",
        "notes.pdf",
        ["Page two parent", "Page five parent"],
        [["Page two child"], ["Page five child"]],
        metadata={"doc_type": "lecture_notes"},
        parent_page_numbers=[2, 5],
        parent_section_paths=["1 Overview", "2 Results"],
        embedding_texts_by_parent=[
            ["Course: PHY101 | raw page two"],
            ["Course: PHY101 | raw page five"],
        ],
    )

    assert inserted == 2
    assert cursor.parent_page_numbers == [2, 5]
    assert cursor.parent_section_paths == ["1 Overview", "2 Results"]
    assert cursor.parent_doc_types == ["lecture_notes", "lecture_notes"]
    assert [row[-1] for row in cursor.chunk_rows] == [2, 5]
    assert [row[-2] for row in cursor.chunk_rows] == [1, 2]
    assert [row[3] for row in cursor.chunk_rows] == [
        "Page two child",
        "Page five child",
    ]
    assert embedding.embedded_texts == [
        "Course: PHY101 | raw page two",
        "Course: PHY101 | raw page five",
    ]
    assert embedding.hybrid_calls == 1


def test_hierarchical_upsert_shares_single_hybrid_encoding_with_qdrant():
    class TrackingEmbedding(_FakeEmbedding):
        def __init__(self) -> None:
            super().__init__()
            self.encoded_vectors = ([[0.1, 0.2]], [{7: 0.25}])

        def embed_hybrid(self, texts: list[str]):
            self.hybrid_calls += 1
            self.embedded_texts = list(texts)
            return self.encoded_vectors

    embedding = TrackingEmbedding()

    class FakePgBackend:
        encoded_hybrid = None

        def upsert_hierarchical_document(self, *args, encoded_hybrid=None, **kwargs):
            self.encoded_hybrid = encoded_hybrid
            return 1

    class FakeQdrantBackend:
        encoded_hybrid = None

        def upsert_document(self, *, document_id, payloads, encoded_hybrid):
            self.encoded_hybrid = encoded_hybrid

    store = vector_store_module.VectorStore.__new__(
        vector_store_module.VectorStore
    )
    store._provider_embedding = embedding
    store._pg_backend = FakePgBackend()
    store._qdrant_backend = FakeQdrantBackend()

    inserted = store.upsert_hierarchical_document(
        "document-1",
        "notes.pdf",
        ["Full parent"],
        [["Raw child"]],
        embedding_texts_by_parent=[["Prefixed embedding text"]],
        qdrant_payloads_by_parent=[[{"doc_id": "document-1"}]],
    )

    assert inserted == 1
    assert embedding.hybrid_calls == 1
    assert embedding.embedded_texts == ["Prefixed embedding text"]
    assert store._pg_backend.encoded_hybrid is embedding.encoded_vectors
    assert store._qdrant_backend.encoded_hybrid is embedding.encoded_vectors


def test_chroma_fallback_preserves_known_pages_and_allows_legacy_pages(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(vector_store_module, "chromadb", None)
    store = vector_store_module.VectorStore(
        persist_directory=tmp_path,
        backend="chromadb",
    )

    store.upsert_hierarchical_document(
        "document-1",
        "notes.pdf",
        ["Legacy page", "Known page"],
        [["Legacy child"], ["Known child"]],
        parent_page_numbers=[None, 5],
        embedding_texts_by_parent=[
            ["Course: PHY101 | Legacy child"],
            ["Course: PHY101 | Known child"],
        ],
    )

    assert {
        result.page_number for result in store._fallback_query("", 2)
    } == {None, 5}
    assert [record["text"] for record in store._fallback_records] == [
        "Legacy child",
        "Known child",
    ]
    assert [record["embedding_text"] for record in store._fallback_records] == [
        "Course: PHY101 | Legacy child",
        "Course: PHY101 | Known child",
    ]
