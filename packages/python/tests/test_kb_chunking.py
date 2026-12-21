"""Delta's chunking, ported as is (docs/knowledge_base_scope_plan.md): its tests, from delta's
``tests/test_kb_index.py``, run unchanged against ``analytiq_data/kb/chunking.py``."""

import pytest

from analytiq_data.kb import ChunkingConfig, KbConfig
from analytiq_data.kb.chunking import chunk_pages, count_tokens, heading_path, join_pages, page_range
from analytiq_data.kb.index import chunk_config_hash
from analytiq_data.kb.models import COHERE_V4

pytestmark = pytest.mark.ci

PARA = (
    "The insured reported water damage in the kitchen after a pipe burst on Tuesday. "
    "The adjuster inspected the property and found damage to the floor and cabinets. "
)


def _cfg(**chunking) -> ChunkingConfig:
    return ChunkingConfig.model_validate(chunking)


def test_a_token_is_about_four_characters():
    assert (count_tokens(""), count_tokens("abcd"), count_tokens("abcde")) == (0, 1, 2)


def test_pages_are_joined_and_their_stretches_found():
    text, spans = join_pages(["one", "two", "three"], _cfg().preprocess)
    assert text == "one\n\ntwo\n\nthree"
    assert spans == [(1, 0, 3), (2, 5, 8), (3, 10, 15)]
    assert page_range(0, 3, spans) == (1, 1)
    assert page_range(2, 6, spans) == (1, 2)  # from page 1 into page 2
    assert page_range(3, 5, spans) == (1, 1)  # the break counts for the page before
    assert page_range(6, 14, spans) == (2, 3)
    assert page_range(0, 0, []) == (1, 1)


def test_text_is_cleaned_before_it_is_cut():
    pre = {
        "strip_page_numbers": True,
        "strip_page_breaks": True,
        "strip_patterns": ["CONFIDENTIAL.*"],
    }
    text, _ = join_pages(
        ["12\nBody\n---\nmore CONFIDENTIAL DO NOT COPY\n"], _cfg(preprocess=pre).preprocess
    )
    assert "12" not in text and "---" not in text and "CONFIDENTIAL" not in text
    assert "Body" in text and "more" in text


def test_the_heading_path_follows_the_headings_above_a_position():
    doc = "# A\n\ntext\n\n## B\n\nmore\n\n### C\n\nend\n\n## D\n\nlast"
    assert heading_path(doc, doc.index("more"), 3) == "A > B"
    assert heading_path(doc, doc.index("end"), 3) == "A > B > C"
    assert heading_path(doc, doc.index("last"), 3) == "A > D"  # a new heading closes the ones below
    assert heading_path(doc, doc.index("end"), 2) == "A > B"  # as deep as asked
    assert heading_path(doc, 0, 3) == ""


@pytest.mark.parametrize("chunker", ["recursive", "token", "word", "sentence"])
def test_every_chunker_cuts_the_text_with_its_pages(chunker):
    pages = ["# Loss notice\n\n" + PARA * 8, "## Coverage\n\n" + PARA * 6, "Closing. " + PARA * 5]
    cfg = _cfg(preset="custom", chunker_type=chunker, chunk_size=100, chunk_overlap=20)
    chunks = chunk_pages(pages, cfg)
    assert len(chunks) > 3
    assert [c.index for c in chunks] == list(range(len(chunks)))
    assert all(c.text.strip() and c.token_count > 0 for c in chunks)
    assert chunks[0].page_start == 1 and chunks[-1].page_end == 3
    assert all(1 <= c.page_start <= c.page_end <= 3 for c in chunks)
    assert [c.page_start for c in chunks] == sorted(c.page_start for c in chunks)
    # Nothing is lost: the text of the first page is in the passages that start on it.
    assert "Loss notice" in chunks[0].text


def test_page_ranges_are_right_when_the_text_repeats():
    pages = [PARA * 14 for _ in range(4)]  # the same text on every page
    chunks = chunk_pages(pages, _cfg())
    assert len(chunks) >= 4
    assert chunks[0].page_start == 1 and chunks[-1].page_end == 4
    starts = [c.page_start for c in chunks]
    assert starts == sorted(starts) and chunks[-1].page_start >= 3


def test_the_overlap_repeats_the_start_of_the_next_passage():
    pages = [PARA * 12]
    plain = chunk_pages(pages, _cfg(preset="custom", chunk_size=100, chunk_overlap=0))
    overlapped = chunk_pages(pages, _cfg(preset="custom", chunk_size=100, chunk_overlap=30))
    assert len(plain) == len(overlapped)
    assert overlapped[0].text.startswith(plain[0].text)
    assert len(overlapped[0].text) > len(plain[0].text)
    assert overlapped[0].text.endswith(
        plain[1].text[: len(overlapped[0].text) - len(plain[0].text)]
    )


def test_a_table_with_wide_rows_is_cut_again_to_the_size():
    """The row count a table is cut by assumes average rows: wide ones made passages over the size,
    which an embedding model refuses (the document then failed indexing for good)."""
    wide = "cell " * 120  # 600 characters, 150 tokens a cell
    rows = "\n".join(f"| Row {i} | {wide} | {wide} |" for i in range(12))
    huge = "x" * 4000  # a row that is over the size by itself
    pages = [PARA + "\n\n| Item | A | B |\n|---|---|---|\n" + rows + f"\n| Big | {huge} | y |\n"]
    size = 200
    chunks = chunk_pages(pages, _cfg(preset="custom", chunk_size=size, chunk_overlap=0))
    tables = [c for c in chunks if c.chunk_type == "table"]
    assert len(tables) > 12  # a row of its own at least, and the huge one in pieces
    assert all(c.token_count <= size for c in tables)
    assert all(c.text.startswith("| Item | A | B |") for c in tables)  # the header repeats
    joined = "".join(c.text for c in tables)
    assert all(f"| Row {i} |" in joined for i in range(12))
    assert joined.count("x") == 4000  # nothing of the huge row is lost


def test_a_table_is_cut_by_rows_with_its_header():
    rows = "\n".join(f"| Row {i} | {i * 10} |" for i in range(60))
    pages = [PARA + "\n\n| Item | Amount |\n|---|---|\n" + rows + "\n\n" + PARA]
    chunks = chunk_pages(pages, _cfg(preset="custom", chunk_size=200, chunk_overlap=0))
    tables = [c for c in chunks if c.chunk_type == "table"]
    assert len(tables) >= 2 and all("Item" in c.text for c in tables)  # the header repeats
    assert any(c.chunk_type == "prose" for c in chunks)
    assert all(c.page_start == 1 for c in chunks)


def test_a_table_at_the_end_of_the_text_keeps_its_last_row():
    rows = "\n".join(f"| Row {i} | {i * 10} |" for i in range(5))
    chunks = chunk_pages(["## Schedule\n\n| Item | Amount |\n| --- | --- |\n" + rows], _cfg())
    assert [c.chunk_type for c in chunks] == ["prose", "table"]
    assert chunks[1].text.rstrip().endswith("| Row 4 | 40 |")


def test_the_heading_path_goes_in_front_of_the_embedded_text_only():
    pages = ["# Loss notice\n\nIntro.\n\n## Coverage\n\n" + PARA * 10]
    cfg = _cfg(
        preset="custom", chunk_size=100, chunk_overlap=0, preprocess={"prepend_heading_path": True}
    )
    chunks = chunk_pages(pages, cfg)
    deep = [c for c in chunks if c.heading_path == "Loss notice > Coverage"]
    assert deep and all(c.embedding_input.startswith("Loss notice > Coverage\n\n") for c in deep)
    assert all(not c.text.startswith("Loss notice > Coverage") for c in deep)
    plain = chunk_pages(pages, _cfg(preset="custom", chunk_size=100, chunk_overlap=0))
    assert all(c.heading_path == "" and c.embedding_input == c.text for c in plain)


def test_no_text_makes_no_passages():
    assert chunk_pages([], _cfg()) == []
    assert chunk_pages(["", "  \n "], _cfg()) == []


def test_the_chunk_hash_follows_the_text_and_the_settings():
    cfg = _cfg(preset="custom", chunk_size=50, chunk_overlap=0)
    one = chunk_pages(["alpha beta " * 80], cfg)
    again = chunk_pages(["alpha beta " * 80], cfg)
    assert [c.text_hash for c in one] == [
        c.text_hash for c in again
    ]  # the same text, the same hash
    assert len({c.text_hash for c in one}) > 1  # different text, different hashes

    base = KbConfig()
    assert chunk_config_hash(base) == chunk_config_hash(KbConfig())
    assert chunk_config_hash(base) != chunk_config_hash(
        KbConfig.model_validate({"chunking": {"preset": "short"}})
    )
    assert chunk_config_hash(base) != chunk_config_hash(
        KbConfig.model_validate({"chunking": {"preprocess": {"strip_page_numbers": True}}})
    )
    # The model is not part of it: changing the model keeps the passages.
    assert chunk_config_hash(base) == chunk_config_hash(
        KbConfig.model_validate({"embedding_model": COHERE_V4.id})
    )
    # A custom setting that equals a preset's is the same chunking.
    assert chunk_config_hash(base) == chunk_config_hash(
        KbConfig.model_validate(
            {"chunking": {"preset": "custom", "chunk_size": 512, "chunk_overlap": 128}}
        )
    )
