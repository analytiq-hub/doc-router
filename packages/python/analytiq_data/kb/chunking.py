"""Cutting a document's OCR text into passages (the knowledge base plan; delta's
``analytiq_data/kb/chunking.py``, ported as is).

A port of doc-router's ``kb/indexing.py`` chunking on Chonkie, with these differences: the input is
the OCR's page texts (not a Textract document), so a chunk's page range comes from the pages'
offsets in the joined text; and sizes are counted in **estimated tokens** (4 characters each), with
no tokenizer to download (doc-router's own ``chunk_size`` was in characters for the recursive
chunker, whatever its name said). The ``word`` chunker counts words, as its name says.

``chunk_pages`` is synchronous and CPU-bound: run it in a worker thread.
"""

from __future__ import annotations

import hashlib
import re
import warnings
from dataclasses import dataclass
from typing import Any

from .config import ChunkingConfig, ChunkingPreprocess

CHARS_PER_TOKEN = 4
PAGE_SEPARATOR = "\n\n"
# A table is cut by rows, as many as fit a passage of this size at about 20 tokens a row.
TOKENS_PER_TABLE_ROW = 20
MIN_TABLE_ROWS = 3


def count_tokens(text: str) -> int:
    """The tokens of a text, estimated: about 4 characters each (English; a model's own count
    differs, the limits leave plenty of room)."""
    return -(-len(text) // CHARS_PER_TOKEN)


@dataclass
class Chunk:
    index: int
    text: str
    token_count: int
    page_start: int  # 1-based
    page_end: int
    chunk_type: str  # prose | table | code
    heading_path: str
    embedding_input: str  # what is embedded: the text, with its heading path in front when asked

    @property
    def text_hash(self) -> bytes:
        return hashlib.sha256(self.embedding_input.encode("utf-8")).digest()


def strip_text(text: str, pre: ChunkingPreprocess) -> str:
    """The text with the configured boilerplate removed."""
    if pre.strip_page_breaks:
        text = re.sub(r"\n---\n", "\n\n", text)
    if pre.strip_page_numbers:
        text = re.sub(r"^\d+[ \t]*\n", "", text, flags=re.MULTILINE)
    for pattern in pre.strip_patterns:
        if pattern.strip():
            text = re.sub(pattern, "", text, flags=re.MULTILINE)
    return text


def join_pages(pages: list[str], pre: ChunkingPreprocess) -> tuple[str, list[tuple[int, int, int]]]:
    """The pages' text, one after another, and where each page is in it: ``(page, start, end)``,
    pages counted from 1."""
    parts: list[str] = []
    spans: list[tuple[int, int, int]] = []
    cursor = 0
    for number, page in enumerate(pages, start=1):
        body = strip_text(page, pre)
        spans.append((number, cursor, cursor + len(body)))
        parts.append(body)
        cursor += len(body)
        if number < len(pages):
            parts.append(PAGE_SEPARATOR)
            cursor += len(PAGE_SEPARATOR)
    return "".join(parts), spans


def page_range(start: int, end: int, spans: list[tuple[int, int, int]]) -> tuple[int, int]:
    """The pages a ``[start, end)`` stretch of the joined text covers (a page break counts for the
    page before it)."""
    if not spans:
        return (1, 1)

    def page_at(position: int) -> int:
        before = 0
        for number, first, last in spans:
            if position < first:
                return before or number
            if position < last:
                return number
            before = number
        return before

    return (page_at(start), page_at(max(start, end - 1)))


def heading_path(text: str, position: int, depth: int) -> str:
    """The markdown headings above ``position``, as ``A > B`` (``depth`` levels deep)."""
    path: dict[int, str] = {}
    for marks, title in re.findall(rf"^(#{{1,{depth}}})\s+(.+)$", text[:position], re.MULTILINE):
        path[len(marks)] = title.strip()
        for deeper in [level for level in path if level > len(marks)]:
            del path[deeper]  # a new heading closes the ones below it
    return " > ".join(path[level] for level in sorted(path))


def _locate(source: str, pieces: list[Piece]) -> list[tuple[int, int]]:
    """Where each piece starts and ends in the source. Chonkie's own start offset is used when it
    is right (the text at it is the piece); else the piece is searched for, in order (text repeated
    in a document would fool a search alone). A piece that is not a stretch of the source (a
    table's rows with their header repeated) takes the stretch of the segment it came from."""
    spans: list[tuple[int, int]] = []
    cursor = 0
    previous = 0
    for body, _kind, segment, hint in pieces:
        if hint is not None and source.startswith(body, hint):
            position = hint
        else:
            position = source.find(body, cursor)
            if position == -1:  # an overlap longer than the piece: it starts before the cursor
                position = source.find(body, previous)
        if position == -1:
            spans.append(segment or (cursor, cursor))
            continue
        spans.append((position, position + len(body)))
        previous = position
        cursor = position + 1
    return spans


def _recursive_rules(depth: int) -> Any:
    from chonkie.types import RecursiveLevel, RecursiveRules

    return RecursiveRules(
        levels=[
            RecursiveLevel(
                pattern=rf"(?m)(?=^#{{1,{depth}}} )", include_delim="next", pattern_mode="split"
            ),
            RecursiveLevel(delimiters=["\n\n"]),
            RecursiveLevel(delimiters=[". ", "! ", "? "]),
            RecursiveLevel(whitespace=True),
            RecursiveLevel(),
        ]
    )


def _overlap(chunks: list[Any], overlap: int) -> list[Any]:
    """The next chunk's first ``overlap`` tokens added to each chunk's end."""
    if overlap <= 0 or len(chunks) < 2:
        return chunks
    from chonkie import OverlapRefinery

    refinery = OverlapRefinery(
        tokenizer="character", context_size=overlap * CHARS_PER_TOKEN, mode="token"
    )
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", category=UserWarning, module="chonkie.refinery.overlap")
        return refinery.refine(chunks)


# A passage: its text, its kind, the segment of the source it came from (when it is one), and
# where Chonkie says it starts in the source (a hint, checked).
Piece = tuple[str, str, tuple[int, int] | None, int | None]


def _markdown_segments(parsed: Any, source: str) -> list[tuple[str, str, int, int]]:
    """The prose, tables and code of a parsed markdown text, in order: (kind, text, start, end)."""
    items: list[tuple[str, str, int, int]] = []
    for chunk in getattr(parsed, "chunks", None) or []:
        if (chunk.text or "").strip():
            items.append(("prose", chunk.text, chunk.start_index, chunk.end_index))
    for table in getattr(parsed, "tables", None) or []:
        items.append(("table", table.content, table.start_index, table.end_index))
    for code in getattr(parsed, "code", None) or []:
        items.append(
            ("code", source[code.start_index : code.end_index], code.start_index, code.end_index)
        )
    for image in getattr(parsed, "images", None) or []:
        items.append(
            (
                "prose",
                source[image.start_index : image.end_index],
                image.start_index,
                image.end_index,
            )
        )
    items.sort(key=lambda item: (item[2], item[3]))
    return items


_SEPARATOR_ROW = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")


def _fit_table_chunk(text: str, size: int) -> list[str]:
    """The table passage as passages of at most ``size`` tokens. ``TableChunker`` cuts by a row
    count that assumes rows of an average width, so a table with wide rows makes a passage far over
    the size (and over what an embedding model accepts: the document would fail indexing for
    good). A passage over the size is cut again by rows, each part with the header repeated; a
    row that alone does not fit is cut by characters, each piece under the header too."""
    if count_tokens(text) <= size:
        return [text]
    limit = size * CHARS_PER_TOKEN  # characters
    lines = text.split("\n")
    has_header = len(lines) >= 2 and bool(_SEPARATOR_ROW.match(lines[1]))
    header = lines[:2] if has_header else []
    rows = lines[2:] if has_header else lines
    if header and len("\n".join(header)) + 1 > limit // 2:
        header = []  # a header that takes half the passage is not repeated
    room = limit - (len("\n".join(header)) + 1 if header else 0)
    parts: list[list[str]] = []
    current: list[str] = []
    used = 0
    for row in rows:
        for piece in [row[i : i + room] for i in range(0, max(len(row), 1), room)]:
            if current and used + len(piece) + 1 > room:
                parts.append(current)
                current, used = [], 0
            current.append(piece)
            used += len(piece) + 1
    if current:
        parts.append(current)
    return ["\n".join([*header, *part]) for part in parts]


def _recursive_pieces(text: str, size: int, overlap: int, pre: ChunkingPreprocess) -> list[Piece]:
    """The ``recursive`` chunker: markdown-aware, a table cut by rows, code kept apart."""
    from chonkie import RecursiveChunker, TableChunker
    from chonkie.chef import MarkdownChef

    # Chonkie counts characters here (a callable cannot split a text), so the size is 4 per token.
    prose = RecursiveChunker(
        tokenizer="character",
        chunk_size=size * CHARS_PER_TOKEN,
        rules=_recursive_rules(pre.heading_split_depth),
    )
    code = RecursiveChunker(tokenizer="character", chunk_size=size * CHARS_PER_TOKEN)
    table = TableChunker(
        tokenizer="row", chunk_size=max(MIN_TABLE_ROWS, size // TOKENS_PER_TABLE_ROW)
    )
    pieces: list[Piece] = []
    # Chonkie's Markdown parser leaves a table's last row out of the table when the text ends on it
    # (it is then a prose passage with no header); a final line break keeps it in. Positions are
    # unchanged: the break is after the end. Only then: it would move where prose is cut.
    if text.rstrip(" ").endswith("|"):
        text += "\n"
    for kind, body, start, end in _markdown_segments(MarkdownChef().parse(text), text):
        if not body.strip():
            continue
        segment = (start, end)
        if kind == "table":
            pieces += [
                (part, "table", segment, None)
                for c in table.chunk(body)
                for part in _fit_table_chunk(c.text, size)
            ]
        elif kind == "code":
            pieces += [(c.text, "code", segment, start + c.start_index) for c in code.chunk(body)]
        else:
            pieces += [
                (c.text, "prose", segment, start + c.start_index)
                for c in _overlap(prose.chunk(body), overlap)
            ]
    return pieces


def _plain_pieces(text: str, chunker: str, size: int, overlap: int) -> list[Piece]:
    from chonkie import SentenceChunker, TokenChunker

    if chunker == "token":  # tokens are 4 characters here
        made = TokenChunker(
            tokenizer="character",
            chunk_size=size * CHARS_PER_TOKEN,
            chunk_overlap=overlap * CHARS_PER_TOKEN,
        ).chunk(text)
    elif chunker == "word":
        made = TokenChunker(tokenizer="word", chunk_size=size, chunk_overlap=overlap).chunk(text)
    else:
        made = SentenceChunker(
            tokenizer="character",
            chunk_size=size * CHARS_PER_TOKEN,
            chunk_overlap=overlap * CHARS_PER_TOKEN,
        ).chunk(text)
    return [(c.text, "prose", None, c.start_index) for c in made]


def chunk_pages(pages: list[str], cfg: ChunkingConfig) -> list[Chunk]:
    """The passages of a document's OCR pages, in order; none when there is no text."""
    pre = cfg.preprocess
    text, spans = join_pages(pages, pre)
    if not text.strip():
        return []
    chunker, size, overlap = cfg.effective()
    pieces = (
        _recursive_pieces(text, size, overlap, pre)
        if chunker == "recursive"
        else _plain_pieces(text, chunker, size, overlap)
    )
    pieces = [piece for piece in pieces if piece[0].strip()]
    located = _locate(text, pieces)
    chunks: list[Chunk] = []
    for index, ((body, kind, _, _), (start, end)) in enumerate(zip(pieces, located, strict=True)):
        path = (
            heading_path(text, start, pre.heading_split_depth) if pre.prepend_heading_path else ""
        )
        first, last = page_range(start, end, spans)
        chunks.append(
            Chunk(
                index=index,
                text=body,
                token_count=count_tokens(body),
                page_start=first,
                page_end=last,
                chunk_type=kind,
                heading_path=path,
                embedding_input=f"{path}\n\n{body}" if path else body,
            )
        )
    return chunks
