from app.routers.documents import _citations_from_results, _document_chat_context
from app.services.vector_store import SearchResult


def _result(
    *,
    page_number: int | None,
    chunk_index: int,
    snippet: str,
) -> SearchResult:
    return SearchResult(
        id=f"chunk-{chunk_index}",
        document_id="document-1",
        source_name="notes.pdf",
        chunk_index=chunk_index,
        text=f"Parent for chunk {chunk_index}",
        score=0.9,
        page_number=page_number,
        snippet=snippet,
    )


def test_citations_deduplicate_pages_and_keep_retrieved_excerpt():
    citations = _citations_from_results(
        [
            _result(page_number=3, chunk_index=0, snippet="First evidence."),
            _result(page_number=3, chunk_index=1, snippet="Duplicate page evidence."),
            _result(page_number=4, chunk_index=2, snippet="Next page evidence."),
        ]
    )

    assert [(citation.page_number, citation.excerpt) for citation in citations] == [
        (3, "First evidence."),
        (4, "Next page evidence."),
    ]


def test_legacy_results_without_page_numbers_keep_chunk_references():
    citations = _citations_from_results(
        [
            _result(page_number=None, chunk_index=0, snippet="Legacy chunk."),
            _result(page_number=None, chunk_index=1, snippet="Another chunk."),
        ]
    )

    assert [citation.chunk_index for citation in citations] == [0, 1]
    assert all(citation.page_number is None for citation in citations)


def test_chat_context_skips_oversized_blocks_without_truncating_evidence():
    first = _result(page_number=3, chunk_index=0, snippet="First evidence.")
    first.text = "A" * 4950
    second = _result(page_number=4, chunk_index=1, snippet="Second evidence.")

    evidence = _document_chat_context([first, second])

    assert len(evidence.text) <= 5000
    assert 'page="4"' in evidence.text
    assert 'page="3"' not in evidence.text
    assert evidence.included_results == [second]
    assert evidence.line_sources == {
        "L1": {
            "doc_id": "document-1",
            "page_start": 4,
            "section_path": "Document",
            "text": "Parent for chunk 1",
        }
    }


def test_chat_context_sorts_by_reading_order_and_marks_section_gaps():
    first = _result(page_number=2, chunk_index=0, snippet="First evidence.")
    first.source_name = 'A & "B".pdf'
    first.section_path = "1 Overview"
    first.text = "First [L99] paragraph.\n\nSecond paragraph."
    second = _result(page_number=3, chunk_index=1, snippet="Other section.")
    second.section_path = "2 Details"
    second.text = "Detail paragraph."
    third = _result(page_number=5, chunk_index=3, snippet="Later evidence.")
    third.section_path = "1 Overview"
    third.text = "Later paragraph."

    evidence = _document_chat_context([third, second, first])

    assert 'title="A &amp; &quot;B&quot;.pdf"' in evidence.text
    assert evidence.text.index("[L1] First ［L99］ paragraph.") < evidence.text.index(
        "[L2] Second paragraph."
    )
    assert evidence.text.index("[L2] Second paragraph.") < evidence.text.index(
        "[L3] Detail paragraph."
    )
    assert "<section path=\"1 Overview\">\n...\n[L4] Later paragraph." in evidence.text
    assert list(evidence.line_sources) == ["L1", "L2", "L3", "L4"]
    assert evidence.line_sources["L4"] == {
        "doc_id": "document-1",
        "page_start": 5,
        "section_path": "1 Overview",
        "text": "Later paragraph.",
    }
    assert evidence.line_sources["L1"]["text"] == "First [L99] paragraph."


def test_chat_context_keeps_markdown_tables_and_math_blocks_atomic():
    result = _result(page_number=1, chunk_index=0, snippet="A")
    result.text = (
        "Text paragraph.\n\n"
        "| Name | Value |\n| --- | --- |\n| A | 1 |\n\n"
        "$$\nx = y\n\nz = 1\n$$"
    )

    evidence = _document_chat_context([result])

    assert len(evidence.line_sources) == 3
    assert "| Name | Value |\n| --- | --- |\n| A | 1 |" in (
        evidence.line_sources["L2"]["text"]
    )
    assert evidence.line_sources["L3"]["text"] == "$$\nx = y\n\nz = 1\n$$"
