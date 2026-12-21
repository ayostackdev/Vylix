from __future__ import annotations

import re
from dataclasses import dataclass
from html import escape
from typing import TypedDict

from app.services.vector_store import SearchResult


class EvidenceLineSource(TypedDict):
    doc_id: str
    page_start: int | None
    section_path: str
    text: str


@dataclass(slots=True)
class EvidenceContext:
    text: str
    line_sources: dict[str, EvidenceLineSource]
    included_results: list[SearchResult]


@dataclass(slots=True)
class _EvidenceBlock:
    result: SearchResult
    text: str


def build_evidence_context(
    results: list[SearchResult],
    *,
    max_chars: int,
) -> EvidenceContext:
    ordered_results = sorted(
        results, key=lambda result: (result.document_id, result.chunk_index)
    )
    blocks: list[_EvidenceBlock] = []
    seen_blocks: set[tuple[str, str]] = set()
    for result in ordered_results:
        parent_key = result.parent_id or result.text
        dedupe_key = (result.document_id, parent_key)
        if dedupe_key in seen_blocks:
            continue
        seen_blocks.add(dedupe_key)
        blocks.extend(
            _EvidenceBlock(result=result, text=text)
            for text in _split_evidence_blocks(result.text)
        )

    selected: list[_EvidenceBlock] = []
    for block in blocks:
        candidate = [*selected, block]
        rendered, _ = _render_context(candidate)
        if len(rendered) <= max_chars:
            selected.append(block)

    context_text, line_sources = _render_context(selected)
    included_result_ids = {id(block.result) for block in selected}
    included_results = [
        result
        for result in ordered_results
        if id(result) in included_result_ids
    ]
    return EvidenceContext(context_text, line_sources, included_results)


def _render_context(
    blocks: list[_EvidenceBlock],
) -> tuple[str, dict[str, EvidenceLineSource]]:
    context: list[str] = []
    line_sources: dict[str, EvidenceLineSource] = {}
    line_number = 0
    position = 0

    while position < len(blocks):
        document_id = blocks[position].result.document_id
        end = position
        while end < len(blocks) and blocks[end].result.document_id == document_id:
            end += 1
        document_blocks = blocks[position:end]
        first_result = document_blocks[0].result
        pages = _document_pages(document_blocks)
        context.append(
            f'<document title="{_xml_attribute(first_result.source_name)}" '
            f'type="{_xml_attribute(first_result.doc_type)}" '
            f'page="{_xml_attribute(pages)}">'
        )

        current_section: str | None = None
        last_chunk_by_section: dict[str, int] = {}
        last_result_by_section: dict[str, int] = {}
        for block in document_blocks:
            result = block.result
            section_path = result.section_path or "Document"
            if section_path != current_section:
                if current_section is not None:
                    context.append("</section>")
                context.append(
                    f'<section path="{_xml_attribute(section_path)}">'
                )
                current_section = section_path

            chunk_order = result.chunk_index
            previous_chunk = last_chunk_by_section.get(section_path)
            previous_result = last_result_by_section.get(section_path)
            if (
                previous_chunk is not None
                and previous_result != id(result)
                and chunk_order > previous_chunk + 1
            ):
                context.append("...")

            line_number += 1
            line_id = f"L{line_number}"
            source_text = re.sub(
                r"\[(L\d+(?:\s*,\s*L\d+)*)\]",
                lambda match: f"［{match.group(1)}］",
                block.text,
            )
            context.append(f"[{line_id}] {escape(source_text)}")
            line_sources[line_id] = {
                "doc_id": result.document_id,
                "page_start": result.page_start
                if result.page_start is not None
                else result.page_number,
                "section_path": section_path,
                "text": block.text,
            }
            last_chunk_by_section[section_path] = chunk_order
            last_result_by_section[section_path] = id(result)

        if current_section is not None:
            context.append("</section>")
        context.append("</document>")
        position = end

    return "\n".join(context), line_sources


def _document_pages(blocks: list[_EvidenceBlock]) -> str:
    pages: set[str] = set()
    for block in blocks:
        result = block.result
        start = result.page_start
        if start is None:
            start = result.page_number
        end = result.page_end
        if end is None:
            end = start
        if start is None:
            continue
        pages.add(str(start) if end is None or end == start else f"{start}-{end}")
    return (
        ",".join(sorted(pages, key=lambda value: int(value.split("-", 1)[0])))
        or "unknown"
    )


def _xml_attribute(value: str) -> str:
    return escape(" ".join(value.split()), quote=True)


def _split_evidence_blocks(text: str) -> list[str]:
    lines = text.splitlines()
    blocks: list[str] = []
    position = 0

    while position < len(lines):
        if not lines[position].strip():
            position += 1
            continue

        math_closer = _math_closer(lines[position])
        if math_closer:
            block, position = _collect_until(lines, position, math_closer)
            blocks.append(block)
            continue

        if _is_table_row(lines[position]):
            table: list[str] = []
            while position < len(lines):
                if _is_table_row(lines[position]):
                    table.append(lines[position])
                    position += 1
                    continue
                if (
                    not lines[position].strip()
                    and position + 1 < len(lines)
                    and _is_table_row(lines[position + 1])
                ):
                    position += 1
                    continue
                break
            blocks.append("\n".join(table).strip())
            continue

        paragraph: list[str] = []
        while position < len(lines):
            if not lines[position].strip():
                break
            if paragraph and (
                _math_closer(lines[position]) or _is_table_row(lines[position])
            ):
                break
            paragraph.append(lines[position])
            position += 1
        if paragraph:
            blocks.append("\n".join(paragraph).strip())

    return [block for block in blocks if block]


def _math_closer(line: str) -> str | None:
    stripped = line.strip()
    if stripped.startswith("$$"):
        return "$$"
    if stripped.startswith(r"\["):
        return r"\]"
    environment = re.match(r"\\begin\{([a-zA-Z*]+)\}", stripped)
    if environment:
        return rf"\end{{{environment.group(1)}}}"
    return None


def _collect_until(lines: list[str], position: int, closer: str) -> tuple[str, int]:
    collected: list[str] = []
    opening_line = position
    while position < len(lines):
        line = lines[position]
        collected.append(line)
        position += 1
        if position - 1 == opening_line and line.strip() == closer:
            continue
        if closer in line and (position - 1 > opening_line or line.strip() != closer):
            break
    return "\n".join(collected).strip(), position


def _is_table_row(line: str) -> bool:
    stripped = line.strip()
    return stripped.startswith("|") and stripped.count("|") >= 2
