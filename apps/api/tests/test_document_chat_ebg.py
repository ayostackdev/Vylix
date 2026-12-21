from __future__ import annotations

import asyncio
from types import SimpleNamespace

from app.routers import documents
from app.services.gemini import GroundedAnswer
from app.services.vector_store import SearchResult


def test_document_chat_returns_structured_answer_and_line_sources(monkeypatch):
    results = [
        SearchResult(
            id="chunk-1",
            document_id="doc-1",
            source_name="Mechanics.pdf",
            chunk_index=1,
            text="Second evidence.",
            score=0.9,
            page_number=2,
            section_path="1 Mechanics",
            doc_type="lecture_notes",
        ),
        SearchResult(
            id="chunk-0",
            document_id="doc-1",
            source_name="Mechanics.pdf",
            chunk_index=0,
            text="First evidence.",
            score=0.8,
            page_number=1,
            section_path="1 Mechanics",
            doc_type="lecture_notes",
        ),
    ]

    class FakeVectorStore:
        def query(self, *_args, **_kwargs):
            return results

    captured: dict[str, object] = {}

    async def fake_threadpool(function, *args, **kwargs):
        return function(*args, **kwargs)

    async def fake_spend_ai_query(*_args):
        return None

    def fake_grounded_chat(query, context, valid_line_ids, *, user_id):
        captured.update(
            query=query,
            context=context,
            valid_line_ids=valid_line_ids,
            user_id=user_id,
        )
        return GroundedAnswer(
            status="answered",
            answer="The first point is established [L1].",
            cited_lines=["L1"],
            missing_info=None,
        )

    monkeypatch.setattr(documents, "_vector_store_for_chat", FakeVectorStore())
    monkeypatch.setattr(documents, "run_in_threadpool", fake_threadpool)
    monkeypatch.setattr(documents, "spend_ai_query", fake_spend_ai_query)
    monkeypatch.setattr(documents, "gemini_grounded_chat", fake_grounded_chat)

    response = asyncio.run(
        documents.chat_with_document(
            documents.ChatRequest(document_id="doc-1", query="What comes first?"),
            _rate_limit=None,
            user=SimpleNamespace(id="user-1"),
            db=object(),
        )
    )

    assert response.status == "answered"
    assert response.cited_lines == ["L1"]
    assert response.line_sources["L1"]["text"] == "First evidence."
    assert response.line_sources["L1"]["page_start"] == 1
    assert captured["valid_line_ids"] == {"L1", "L2"}
    assert captured["context"].index("[L1] First evidence.") < captured[
        "context"
    ].index("[L2] Second evidence.")
