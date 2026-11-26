from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.services.pdf import extract_pdf_pages

try:
    from docling.document_converter import DocumentConverter
except ImportError:  # pragma: no cover - optional dependency
    DocumentConverter = None

logger = logging.getLogger(__name__)

_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".heic"}


@dataclass(slots=True)
class ParsedPage:
    page_number: int
    content: str


@dataclass(slots=True)
class ParsedDocument:
    document_id: str
    source_name: str
    content: str
    markdown: str
    pages: list[ParsedPage]
    metadata: dict[str, Any]


def parse_with_docling(
    source_path: str | Path,
    *,
    document_id: str | None = None,
    source_name: str | None = None,
) -> ParsedDocument:
    path = Path(source_path)
    suffix = path.suffix.lower()
    resolved_document_id = document_id or path.stem
    resolved_source_name = source_name or path.name

    if suffix in _IMAGE_SUFFIXES:
        return _parse_image(path, resolved_document_id, resolved_source_name, suffix)

    if DocumentConverter is not None and suffix == ".pdf":
        converter = DocumentConverter()
        conversion_result = converter.convert(str(path))
        docling_document = conversion_result.document
        markdown_exporter = getattr(docling_document, "export_to_markdown", None)
        markdown = markdown_exporter() if callable(markdown_exporter) else str(docling_document)
        content = getattr(docling_document, "text", None) or markdown
        fallback_pages = extract_pdf_pages(path)
        pages: list[ParsedPage] = []
        fallback_page_numbers: list[int] = []
        for page_number in range(1, len(fallback_pages) + 1):
            page_markdown = (
                markdown_exporter(page_no=page_number)
                if callable(markdown_exporter)
                else ""
            )
            if not page_markdown.strip() and fallback_pages[page_number - 1].strip():
                page_markdown = fallback_pages[page_number - 1]
                fallback_page_numbers.append(page_number)
            pages.append(ParsedPage(page_number, page_markdown))
        return ParsedDocument(
            document_id=resolved_document_id,
            source_name=resolved_source_name,
            content=content,
            markdown=markdown,
            pages=pages,
            metadata=_extraction_metadata(
                "docling",
                suffix,
                pages,
                fallback_page_numbers=fallback_page_numbers,
            ),
        )

    if suffix == ".pdf":
        page_texts = extract_pdf_pages(path)
        content = "\n".join(page_texts).strip()
        pages = [
            ParsedPage(page_number=index, content=text)
            for index, text in enumerate(page_texts, start=1)
        ]
    else:
        content = path.read_text(encoding="utf-8", errors="ignore")
        pages = [ParsedPage(page_number=1, content=content)]

    return ParsedDocument(
        document_id=resolved_document_id,
        source_name=resolved_source_name,
        content=content,
        markdown=content,
        pages=pages,
        metadata=_extraction_metadata("fallback", suffix, pages),
    )


def _parse_image(
    path: Path, document_id: str, source_name: str, suffix: str
) -> ParsedDocument:
    """OCR a snapped handout/photo: shadow-destroy first, then Docling or tesseract."""
    from app.services.imaging import preprocess_handout
    from app.services.ocr import extract_text_with_tesseract

    processed = preprocess_handout(path)

    if DocumentConverter is not None:
        try:
            converter = DocumentConverter()
            conversion_result = converter.convert(str(processed))
            docling_document = conversion_result.document
            markdown_exporter = getattr(docling_document, "export_to_markdown", None)
            markdown = markdown_exporter() if callable(markdown_exporter) else str(
                docling_document
            )
            content = getattr(docling_document, "text", None) or markdown
            if content and content.strip():
                return ParsedDocument(
                    document_id=document_id,
                    source_name=source_name,
                    content=content,
                    markdown=markdown,
                    pages=[ParsedPage(page_number=1, content=markdown)],
                    metadata=_extraction_metadata(
                        "docling", suffix, [ParsedPage(page_number=1, content=markdown)],
                        preprocessed=True,
                    ),
                )
        except Exception as exc:  # pragma: no cover - docling image conversion is flaky
            logger.warning("Docling image OCR failed for %s (%s); falling back.", path, exc)

    text = extract_text_with_tesseract(processed)
    return ParsedDocument(
        document_id=document_id,
        source_name=source_name,
        content=text,
        markdown=text,
        pages=[ParsedPage(page_number=1, content=text)],
        metadata=_extraction_metadata(
            "tesseract", suffix, [ParsedPage(page_number=1, content=text)],
            preprocessed=True,
        ),
    )


def _extraction_metadata(
    parser: str,
    suffix: str,
    pages: list[ParsedPage],
    *,
    fallback_page_numbers: list[int] | None = None,
    preprocessed: bool = False,
) -> dict[str, Any]:
    empty_pages = [page.page_number for page in pages if not page.content.strip()]
    page_count = len(pages)
    metadata: dict[str, Any] = {
        "parser": parser,
        "suffix": suffix,
        "quality": {
            "page_count": page_count,
            "non_empty_page_count": page_count - len(empty_pages),
            "empty_pages": empty_pages,
            "page_coverage": (page_count - len(empty_pages)) / page_count if page_count else 0.0,
        },
    }
    if fallback_page_numbers:
        metadata["fallback_page_numbers"] = fallback_page_numbers
    if preprocessed:
        metadata["preprocessed"] = True
    return metadata