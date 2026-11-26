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


def test_chat_context_and_citations_only_include_complete_prompt_sections():
    first = _result(page_number=3, chunk_index=0, snippet="First evidence.")
    first.text = "A" * 4950
    second = _result(page_number=4, chunk_index=1, snippet="Second evidence.")

    context, included_results = _document_chat_context([first, second])

    assert len(context) <= 5000
    assert "[notes.pdf, p. 3]" in context
    assert "[notes.pdf, p. 4]" not in context
    assert included_results == [first]
    assert [citation.page_number for citation in _citations_from_results(included_results)] == [3]
