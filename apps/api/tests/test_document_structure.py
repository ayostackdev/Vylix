from __future__ import annotations

from types import SimpleNamespace

import fitz

import app.services.docling_parser as docling_parser
import app.services.vector_store as vector_store_module
from app.services.docling_parser import parse_with_docling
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


class _FakeEmbedding:
    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [[0.1, 0.2] for _ in texts]


class _FakeCursor:
    def __init__(self) -> None:
        self.parent_page_numbers: list[int | None] = []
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
            self.parent_page_numbers.append(params[-1])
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
    monkeypatch.setattr(
        vector_store_module, "get_connection", lambda: _FakeConnection(cursor)
    )
    backend = PgVectorBackend(embedding_function=_FakeEmbedding())

    inserted = backend.upsert_hierarchical_document(
        "document-1",
        "notes.pdf",
        ["Page two parent", "Page five parent"],
        [["Page two child"], ["Page five child"]],
        parent_page_numbers=[2, 5],
    )

    assert inserted == 2
    assert cursor.parent_page_numbers == [2, 5]
    assert [row[-1] for row in cursor.chunk_rows] == [2, 5]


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
    )

    assert {
        result.page_number for result in store._fallback_query("", 2)
    } == {None, 5}
