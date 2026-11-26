from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.core.config import get_settings
from app.services.docling_parser import ParsedDocument, parse_with_docling
from app.services.pdf import compress_pdf
from app.services.rag import build_page_aware_hierarchical_chunks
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


def ingest_document(
    source_path: str | Path,
    department_code: str = "COLPHY",
    document_id: str | None = None,
) -> IngestionResult:
    path = Path(source_path)
    compressed_path = compress_pdf(path) if path.suffix.lower() == ".pdf" else path
    parsed_document: ParsedDocument = parse_with_docling(
        compressed_path,
        document_id=document_id or path.stem,
        source_name=path.name,
    )
    parents, children_by_parent, parent_page_numbers = build_page_aware_hierarchical_chunks(
        [(page.page_number, page.content) for page in parsed_document.pages]
    )
    child_count = sum(len(children) for children in children_by_parent)
    insights: StudyInsights = generate_study_insights(
        parsed_document.markdown,
        department_code=department_code,
    )
    _vector_store.upsert_hierarchical_document(
        document_id=parsed_document.document_id,
        source_name=parsed_document.source_name,
        parents=parents,
        children_by_parent=children_by_parent,
        parent_page_numbers=parent_page_numbers,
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