"""Vylix Ingestion Service — handles document upload → parse → chunk → embed → store.

Deployed independently from the main API so the memory-heavy BGE-M3 + docling
workload can run on its own instance (or the same one with separate scaling).

Endpoints:
  POST /ingest   — upload a document and run the full ingestion pipeline
  GET  /search   — vector + hybrid search over ingested chunks
"""

from __future__ import annotations

import logging
import shutil
import sys
import tempfile
from contextlib import suppress
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel

# Ensure the sibling API package is importable (same repo, different service).
API_PARENT = Path(__file__).resolve().parent.parent.parent / "api"
if str(API_PARENT) not in sys.path:
    sys.path.insert(0, str(API_PARENT))

from app.services.ingestion import ingest_document, search_documents  # noqa: E402
from app.services.vector_store import SearchResult  # noqa: E402

logger = logging.getLogger(__name__)

app = FastAPI(title="Vylix Ingestion Service", version="2.0.0")


class IngestResponse(BaseModel):
    document_id: str
    source_name: str
    compressed_path: str
    chunk_count: int
    parser: str
    department_code: str
    summary: str
    questions: list[str]
    tips: list[str]
    extraction_quality: dict[str, Any]


class SearchResultOut(BaseModel):
    id: str
    document_id: str
    source_name: str
    chunk_index: int
    text: str
    score: float
    page_number: int | None = None
    section_path: str | None = None


@app.post("/ingest", response_model=IngestResponse)
async def ingest(
    file: UploadFile = File(...),
    department_code: str = Form(default="COLPHY"),
    course_code: str | None = Form(default=None),
) -> IngestResponse:
    """Upload and ingest a document: parse → chunk → embed → store."""
    suffix = Path(file.filename or "document.pdf").suffix or ".pdf"
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        shutil.copyfileobj(file.file, tmp)
        tmp_path = Path(tmp.name)

    try:
        result = await ingest_document(
            tmp_path,
            department_code=department_code,
            source_name=file.filename or tmp_path.name,
            course_code=course_code or "",
            doc_type="document",
            doc_title=file.filename or tmp_path.name,
        )
        return IngestResponse(
            document_id=result.document_id,
            source_name=result.source_name,
            compressed_path=result.compressed_path,
            chunk_count=result.chunk_count,
            parser=result.parser,
            department_code=result.department_code,
            summary=result.summary,
            questions=result.questions,
            tips=result.tips,
            extraction_quality=result.processing_metadata.get("quality", {}),
        )
    except Exception as exc:
        logger.exception("Ingestion failed for %s", file.filename)
        raise HTTPException(status_code=500, detail=str(exc))
    finally:
        with suppress(FileNotFoundError):
            tmp_path.unlink()


@app.get("/search", response_model=list[SearchResultOut])
async def search(
    query: str = Query(..., min_length=1),
    top_k: int = Query(default=5, ge=1, le=20),
    document_id: str | None = Query(default=None),
) -> list[SearchResultOut]:
    """Vector + hybrid search over ingested document chunks."""
    results = search_documents(query, top_k=top_k)
    if document_id:
        results = [r for r in results if r.document_id == document_id]
    return [
        SearchResultOut(
            id=r.id,
            document_id=r.document_id,
            source_name=r.source_name,
            chunk_index=r.chunk_index,
            text=r.text,
            score=r.score,
            page_number=r.page_number,
            section_path=r.section_path,
        )
        for r in results[:top_k]
    ]


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok", "service": "ingestion"}
