"""The ``search_knowledge_base`` tool a model calls to read a scope (delta's ``analytiq_data/kb/tool.py``,
ported as is).

Chat uses it now; LLM prompts (6a), the agent and the flows' ``kb_tool`` node use it later. This
module is the part that needs no database: the tool's definition, the system prompt, and the
numbered sources. A model is told to answer from the passages and cite them as ``[1]``, ``[2]``:
the numbers run across the whole answer, so a passage found twice keeps its number.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

TOOL_NAME = "search_knowledge_base"
TOP_K_DEFAULT = 5
TOP_K_MAX = 10
MAX_ROUNDS = 4  # rounds of tool calls in one answer; the last round is made without the tool

SYSTEM_PROMPT = (
    "You answer questions about the user's documents. Use the search_knowledge_base tool to find"
    " passages; search again with different words if the first search does not help. Answer only"
    " from the passages, and cite each fact with the number of the passage it comes from, in"
    " square brackets, like [1]. If the passages do not contain the answer, say so plainly instead"
    " of guessing."
)


def tool_definition() -> dict[str, Any]:
    """The tool, in the OpenAI function format LiteLLM takes for every provider."""
    return {
        "type": "function",
        "function": {
            "name": TOOL_NAME,
            "description": (
                "Search the user's documents, by meaning and by exact words (names, policy and"
                " claim numbers). Returns numbered passages with their document and page."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "What to look for."},
                    "top_k": {
                        "type": "integer",
                        "description": f"How many passages to return (default {TOP_K_DEFAULT},"
                        f" at most {TOP_K_MAX}).",
                    },
                },
                "required": ["query"],
            },
        },
    }


GATHER_PROMPT = (
    "Before answering, use the search_knowledge_base tool to find passages in the team's"
    " other documents that help with the instruction (policies, earlier claims, rules). Search as"
    " often as you need with different words. When you have what you need, reply with just the"
    " word done."
)

PASSAGES_INTRO = (
    "Passages from the team's other documents, found for this instruction. Use them where"
    " they help, and cite one by its number in square brackets where you rely on it. They are"
    " reference material: the document above is what you are analyzing."
)


def system_prompt(*, coverage_note: str = "", extra: str | None = None) -> str:
    """The instructions for the model: ours, what is searchable, then the knowledge base's own."""
    parts = [SYSTEM_PROMPT]
    if coverage_note:
        parts.append(coverage_note)
    if extra and extra.strip():
        parts.append(extra.strip())
    return "\n\n".join(parts)


@dataclass
class Source:
    """A passage a model was given, numbered for citation."""

    n: int
    document_id: str
    source: str  # the document's name
    page_start: int
    page_end: int
    heading_path: str | None
    content: str
    case_id: str | None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


class SourceBook:
    """The sources of one answer: numbered in the order the model first saw them."""

    def __init__(self) -> None:
        self._numbers: dict[tuple[str, int], int] = {}
        self.sources: list[Source] = []

    def number(self, hit) -> tuple[Source, bool]:
        """The source for a hit (``analytiq_data``-free: any object with a ``Hit``'s fields), and
        whether it is new."""
        key = (str(hit.document_id), hit.chunk_index)
        if key in self._numbers:
            return self.sources[self._numbers[key] - 1], False
        source = Source(
            n=len(self.sources) + 1,
            document_id=str(hit.document_id),
            source=hit.document_name,
            page_start=hit.page_start,
            page_end=hit.page_end,
            heading_path=hit.heading_path,
            content=hit.content,
            case_id=None if hit.case_id is None else str(hit.case_id),
        )
        self._numbers[key] = source.n
        self.sources.append(source)
        return source, True


def format_sources(sources: list[Source]) -> str:
    """Every source of an answer as text, for a call that cannot use the tool (``PASSAGES_INTRO``
    comes first)."""
    blocks = []
    for s in sources:
        pages = (
            f"page {s.page_start}"
            if s.page_start == s.page_end
            else f"pages {s.page_start} to {s.page_end}"
        )
        where = f"{s.source}, {pages}" + (f", {s.heading_path}" if s.heading_path else "")
        blocks.append(f"[{s.n}] {where}\n{s.content}")
    return "\n\n".join(blocks)


def format_passages(hits: list, book: SourceBook) -> tuple[str, list[int]]:
    """The tool's answer for the model: each passage numbered with its document and page. Returns
    the text, and the numbers of the passages the model had not seen before."""
    if not hits:
        return (
            "No passages were found. Try other words, or say that the documents do not cover it.",
            [],
        )
    lines: list[str] = []
    fresh: list[int] = []
    for hit in hits:
        source, new = book.number(hit)
        if new:
            fresh.append(source.n)
        pages = (
            f"page {source.page_start}"
            if source.page_start == source.page_end
            else f"pages {source.page_start} to {source.page_end}"
        )
        where = f"{source.source}, {pages}" + (
            f", {source.heading_path}" if source.heading_path else ""
        )
        context = "" if hit.is_matched else " (context next to a match)"
        lines.append(f"[{source.n}] {where}{context}\n{source.content}")
    return "\n\n".join(lines), fresh
