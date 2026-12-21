from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.core.config import get_settings
from app.services.docling_parser import ParsedDocument, parse_with_docling
from app.services.post_parse_chunking import build_hierarchical_chunks
from app.services.pdf import compress_pdf
from app.services.study_assistant import StudyInsights, generate_study_insights
from app.services.vector_store import VectorStore

settings = get_settings()
_vector_store = VectorStore(persist_directory=settings.temp_dir / "chromadb")


@dataclass(slots=True)
class IngestionResult:
    document_id: str
    source_name: str
    compressed_path: str
    chunk_count: int
    parser: str
    department_code: str
    summary: str
    questions: list[str]
    tips: list[str]
    processing_metadata: dict[str, Any]


async def ingest_document(
    source_path: str | Path,
    department_code: str = "COLPHY",
    document_id: str | None = None,
    *,
    source_name: str | None = None,
    course_code: str = "",
    doc_type: str = "document",
    doc_title: str | None = None,
    user_id: str | None = None,
    course_id: str | None = None,
    is_shared: bool = False,
) -> IngestionResult:
    path = Path(source_path)
    compressed_path = compress_pdf(path) if path.suffix.lower() == ".pdf" else path
    parsed_document: ParsedDocument = parse_with_docling(
        compressed_path,
        document_id=document_id or path.stem,
        source_name=source_name or path.name,
    )
    chunking = build_hierarchical_chunks(
        [(page.page_number, page.content) for page in parsed_document.pages],
        course_code=course_code,
        doc_type=doc_type,
        doc_title=doc_title or source_name or path.name,
    )
    children_by_parent = chunking.children_by_parent()
    raw_children_by_parent = [
        [child.raw_chunk_text for child in group] for group in children_by_parent
    ]
    embedding_texts_by_parent = [
        [child.embedding_text for child in group] for group in children_by_parent
    ]
    child_page_numbers_by_parent = [
        [child.page_number for child in group] for group in children_by_parent
    ]
    parents = [parent.raw_chunk_text for parent in chunking.parents]
    parent_page_numbers = [parent.page_number for parent in chunking.parents]
    parent_section_paths = [parent.section_path for parent in chunking.parents]
    qdrant_payloads_by_parent = [
        [
            {
                "user_id": user_id,
                "course_id": course_id,
                "doc_id": parsed_document.document_id,
                "doc_title": doc_title or source_name or path.name,
                "doc_type": doc_type,
                "section_path": child.section_path,
                "parent_id": (
                    f"{parsed_document.document_id}:parent:{child.parent_index}"
                ),
                "parent_text": chunking.parents[
                    child.parent_index
                ].raw_chunk_text,
                "parent_token_count": chunking.parents[
                    child.parent_index
                ].token_count,
                "raw_chunk_text": child.raw_chunk_text,
                "page_start": child.page_number,
                "page_end": child.page_end,
                "chunk_order": child.chunk_order,
                "is_shared": is_shared,
            }
            for child in group
        ]
        for group in children_by_parent
    ]
    child_count = len(chunking.children)
    insights: StudyInsights = await generate_study_insights(
        parsed_document.markdown,
        department_code=department_code,
    )
    _vector_store.upsert_hierarchical_document(
        document_id=parsed_document.document_id,
        source_name=parsed_document.source_name,
        parents=parents,
        children_by_parent=raw_children_by_parent,
        metadata={"doc_type": doc_type},
        parent_page_numbers=parent_page_numbers,
        parent_section_paths=parent_section_paths,
        embedding_texts_by_parent=embedding_texts_by_parent,
        child_page_numbers_by_parent=child_page_numbers_by_parent,
        qdrant_payloads_by_parent=qdrant_payloads_by_parent,
    )
    return IngestionResult(
        document_id=parsed_document.document_id,
        source_name=parsed_document.source_name,
        compressed_path=str(compressed_path),
        chunk_count=child_count,
        parser=str(parsed_document.metadata.get("parser", "unknown")),
        department_code=insights.department_code,
        summary=insights.summary,
        questions=insights.questions,
        tips=insights.tips,
        processing_metadata=parsed_document.metadata,
    )


def search_documents(query: str, top_k: int = 5):
    return _vector_store.query(query, top_k=top_k)