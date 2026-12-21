from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Any


MIN_CHILD_TOKENS = 250
MAX_CHILD_TOKENS = 400
MAX_PARENT_TOKENS = 1500

_NUMBERED_HEADING = re.compile(r"^(\d+(?:\.\d+){0,2})\.?\s+(.+?)\s*$")
_MARKDOWN_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_TERMINAL_PUNCTUATION = re.compile(r"""[.?!:]["')\]}]*\s*$""")


@dataclass(slots=True)
class _Block:
    kind: str
    text: str
    page_number: int
    section_path: str = "Document"
    heading_level: int = 0
    heading_title: str = ""
    last_page_number: int | None = None

    def __post_init__(self) -> None:
        if self.last_page_number is None:
            self.last_page_number = self.page_number


@dataclass(slots=True)
class ParentChunk:
    raw_chunk_text: str
    section_path: str
    page_number: int
    page_end: int
    token_count: int


@dataclass(slots=True)
class ChildChunk:
    raw_chunk_text: str
    embedding_text: str
    chunk_order: int
    parent_index: int
    page_number: int
    page_end: int
    section_path: str


@dataclass(slots=True)
class HierarchicalChunks:
    parents: list[ParentChunk]
    children: list[ChildChunk]

    def children_by_parent(self) -> list[list[ChildChunk]]:
        result: list[list[ChildChunk]] = [[] for _ in self.parents]
        for child in self.children:
            result[child.parent_index].append(child)
        return result


@lru_cache(maxsize=1)
def _load_tokenizer() -> Any:
    from app.core.config import get_settings

    try:
        from transformers import AutoTokenizer
    except ImportError as exc:
        raise RuntimeError(
            "The BGE-M3 tokenizer is required for deterministic PDF chunk sizing."
        ) from exc

    return AutoTokenizer.from_pretrained(
        get_settings().bge_m3_model,
        use_fast=True,
    )


def build_hierarchical_chunks(
    pages: list[tuple[int, str]],
    *,
    course_code: str = "",
    doc_type: str = "document",
    doc_title: str = "",
    tokenizer: Any | None = None,
) -> HierarchicalChunks:
    tokenizer = tokenizer or _load_tokenizer()
    blocks = _stitch_page_blocks(pages)
    sections = _assign_section_paths(blocks)

    parents: list[ParentChunk] = []
    children: list[ChildChunk] = []
    next_order = 0

    for section_path, section_blocks in sections:
        units: list[tuple[str, str, int, int]] = []
        for block in section_blocks:
            if block.kind in {"table", "math"}:
                units.append(
                    (
                        block.kind,
                        block.text,
                        block.page_number,
                        block.last_page_number or block.page_number,
                    )
                )
            else:
                units.extend(
                    (
                        "text",
                        part,
                        block.page_number,
                        block.last_page_number or block.page_number,
                    )
                    for part in _split_text(block.text, tokenizer)
                )

        section_children = _pack_child_units(units, tokenizer)
        parent_children: list[list[tuple[str, int, int]]] = []
        current_children: list[tuple[str, int, int]] = []
        current_tokens = 0
        for raw_text, page_number, page_end in section_children:
            child_tokens = _token_count(raw_text, tokenizer)
            if current_children and current_tokens + child_tokens > MAX_PARENT_TOKENS:
                parent_children.append(current_children)
                current_children = []
                current_tokens = 0
            current_children.append((raw_text, page_number, page_end))
            current_tokens += child_tokens
        if current_children:
            parent_children.append(current_children)

        for grouped_children in parent_children:
            parent_index = len(parents)
            parent_text = "\n\n".join(text for text, _, _ in grouped_children)
            parent_page = grouped_children[0][1]
            parent_page_end = grouped_children[-1][2]
            parents.append(
                ParentChunk(
                    parent_text,
                    section_path,
                    parent_page,
                    parent_page_end,
                    _token_count(parent_text, tokenizer),
                )
            )
            for raw_text, page_number, page_end in grouped_children:
                embedding_text = (
                    f"Course: {course_code} | Type: {doc_type} | Title: {doc_title} "
                    f"| Section: {section_path}\n\n{raw_text}"
                )
                children.append(
                    ChildChunk(
                        raw_chunk_text=raw_text,
                        embedding_text=embedding_text,
                        chunk_order=next_order,
                        parent_index=parent_index,
                        page_number=page_number,
                        page_end=page_end,
                        section_path=section_path,
                    )
                )
                next_order += 1

    return HierarchicalChunks(parents=parents, children=children)


def count_bge_tokens(text: str, tokenizer: Any | None = None) -> int:
    return _token_count(text, tokenizer or _load_tokenizer())


def _stitch_page_blocks(pages: list[tuple[int, str]]) -> list[_Block]:
    result: list[_Block] = []
    previous_page: int | None = None

    for page_number, content in pages:
        page_blocks = _parse_page_blocks(page_number, content)
        if (
            previous_page is not None
            and page_number == previous_page + 1
            and result
            and page_blocks
        ):
            previous = result[-1]
            opening = page_blocks[0]
            if (
                previous.last_page_number == page_number - 1
                and previous.kind == opening.kind == "paragraph"
            ):
                if not _TERMINAL_PUNCTUATION.search(previous.text):
                    previous.text = f"{previous.text.rstrip()} {opening.text.lstrip()}"
                    previous.last_page_number = opening.last_page_number
                    page_blocks.pop(0)
            elif (
                previous.last_page_number == page_number - 1
                and previous.kind == opening.kind == "table"
            ):
                if _table_column_count(previous.text) == _table_column_count(opening.text):
                    previous.text = _join_tables(previous.text, opening.text)
                    previous.last_page_number = opening.last_page_number
                    page_blocks.pop(0)
        result.extend(page_blocks)
        previous_page = page_number

    return result


def _parse_page_blocks(page_number: int, content: str) -> list[_Block]:
    blocks: list[_Block] = []
    paragraph: list[str] = []

    def flush_paragraph() -> None:
        if paragraph:
            text = "\n".join(paragraph).strip()
            if text:
                blocks.append(_heading_or_paragraph(text, page_number))
            paragraph.clear()

    lines = content.splitlines()
    index = 0
    while index < len(lines):
        line = lines[index].strip()
        if not line:
            flush_paragraph()
            index += 1
            continue
        math_close = _math_closing_delimiter(line)
        if math_close:
            flush_paragraph()
            math_lines = [line]
            already_closed = line.count(math_close) >= 2
            index += 1
            while not already_closed and index < len(lines):
                math_line = lines[index].strip()
                math_lines.append(math_line)
                index += 1
                if math_line.endswith(math_close):
                    break
            blocks.append(_Block("math", "\n".join(math_lines), page_number))
            continue
        if _is_table_row(line):
            flush_paragraph()
            table_lines = [line]
            index += 1
            while index < len(lines) and _is_table_row(lines[index].strip()):
                table_lines.append(lines[index].strip())
                index += 1
            blocks.append(_Block("table", "\n".join(table_lines), page_number))
            continue
        heading = _heading_or_paragraph(line, page_number)
        if heading.kind == "heading":
            flush_paragraph()
            blocks.append(heading)
        else:
            paragraph.append(line)
        index += 1

    flush_paragraph()
    return blocks


def _heading_or_paragraph(text: str, page_number: int) -> _Block:
    markdown_match = _MARKDOWN_HEADING.match(text)
    heading_text = text
    heading_level = 0
    if markdown_match:
        heading_level = min(len(markdown_match.group(1)), 3)
        heading_text = markdown_match.group(2).strip()

    numbered_match = _NUMBERED_HEADING.match(heading_text)
    if numbered_match:
        heading_level = len(numbered_match.group(1).split("."))
        heading_text = f"{numbered_match.group(1)} {numbered_match.group(2)}"

    if heading_level:
        return _Block(
            "heading",
            text,
            page_number,
            heading_level=heading_level,
            heading_title=heading_text,
        )
    return _Block("paragraph", text, page_number)


def _assign_section_paths(
    blocks: list[_Block],
) -> list[tuple[str, list[_Block]]]:
    heading_titles: list[str] = []
    sections: list[tuple[str, list[_Block]]] = []
    current_path = "Document"

    for block in blocks:
        if block.kind == "heading":
            level = max(1, min(block.heading_level, 3))
            heading_titles[level - 1 :] = [block.heading_title]
            current_path = " > ".join(heading_titles)
        block.section_path = current_path
        if not sections or sections[-1][0] != current_path:
            sections.append((current_path, []))
        sections[-1][1].append(block)
    return sections


def _pack_child_units(
    units: list[tuple[str, str, int, int]],
    tokenizer: Any,
) -> list[tuple[str, int, int]]:
    result: list[tuple[str, int, int]] = []
    current: list[tuple[str, int, int]] = []

    def flush() -> None:
        if current:
            result.append(
                (
                    "\n\n".join(text for text, _, _ in current),
                    current[0][1],
                    current[-1][2],
                )
            )
            current.clear()

    for kind, text, page_number, page_end in units:
        if kind in {"table", "math"}:
            flush()
            result.append((text, page_number, page_end))
            continue

        candidate = "\n\n".join([part for part, _, _ in current] + [text])
        candidate_tokens = _token_count(candidate, tokenizer)
        if current and candidate_tokens > MAX_CHILD_TOKENS:
            flush()
        current.append((text, page_number, page_end))
        if (
            _token_count("\n\n".join(part for part, _, _ in current), tokenizer)
            >= MIN_CHILD_TOKENS
        ):
            flush()
    flush()
    return result


def _split_text(text: str, tokenizer: Any) -> list[str]:
    offsets = tokenizer(
        text,
        add_special_tokens=False,
        return_offsets_mapping=True,
    )["offset_mapping"]
    token_offsets = [(start, end) for start, end in offsets if end > start]
    if len(token_offsets) <= MAX_CHILD_TOKENS:
        return [text]

    result: list[str] = []
    for start_index in range(0, len(token_offsets), MAX_CHILD_TOKENS):
        start = token_offsets[start_index][0]
        end = token_offsets[min(start_index + MAX_CHILD_TOKENS, len(token_offsets)) - 1][1]
        part = text[start:end].strip()
        if part:
            result.append(part)
    return result


def _token_count(text: str, tokenizer: Any) -> int:
    return len(tokenizer.encode(text, add_special_tokens=False))


def _is_table_row(line: str) -> bool:
    return line.startswith("|") or line.count("|") >= 2


def _table_column_count(table: str) -> int:
    first_row = next((line for line in table.splitlines() if line.strip()), "")
    cells = first_row.strip().strip("|").split("|")
    return len(cells)


def _join_tables(first: str, second: str) -> str:
    first_lines = first.splitlines()
    second_lines = second.splitlines()
    if (
        len(first_lines) >= 2
        and len(second_lines) >= 2
        and first_lines[0].strip() == second_lines[0].strip()
        and _is_table_separator(second_lines[1])
    ):
        second_lines = second_lines[2:]
    return "\n".join(first_lines + second_lines)


def _is_table_separator(line: str) -> bool:
    return bool(re.fullmatch(r"\|?[\s:|-]+\|?", line.strip()))


def _math_closing_delimiter(line: str) -> str | None:
    stripped = line.strip()
    if stripped.startswith("$$"):
        return "$$"
    if stripped.startswith(r"\["):
        return r"\]"
    environment = re.match(r"\\begin\{([^}]+)}", stripped)
    if environment:
        return rf"\end{{{environment.group(1)}}}"
    return None
