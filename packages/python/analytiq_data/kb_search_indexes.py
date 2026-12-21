"""MongoDB Search index definitions for the knowledge base's passages (the knowledge base plan, 3).

A team's passages are in ``kb_chunks_<team_id>``, with:
- ``kb_vector_index``: vector search on ``embedding`` (the team model's width), ``document_id`` a filter;
- ``kb_lexical_index``: full text on ``chunk_text`` and ``heading_path``, ``document_id`` a token.

A search filters both to the scope's document ids, so nothing about tags, cases or metadata is
copied onto the passages.

This module lives at ``analytiq_data.kb_search_indexes`` (not under ``kb/``) so migrations can import
it without loading the ``analytiq_data.kb`` package.
"""

KB_VECTOR_INDEX_NAME = "kb_vector_index"
KB_LEXICAL_INDEX_NAME = "kb_lexical_index"
KB_CHUNKS_PREFIX = "kb_chunks_"


def kb_chunks_collection(team_id: str) -> str:
    """The collection of a team's passages."""
    return f"{KB_CHUNKS_PREFIX}{team_id}"


def kb_vector_search_index_definition(embedding_dimensions: int) -> dict:
    """Vector Search index definition (same shape as createSearchIndexes ``indexes[]`` item)."""
    return {
        "name": KB_VECTOR_INDEX_NAME,
        "type": "vectorSearch",
        "definition": {
            "fields": [
                {
                    "type": "vector",
                    "path": "embedding",
                    "numDimensions": embedding_dimensions,
                    "similarity": "cosine",
                },
                {"type": "filter", "path": "document_id"},
            ]
        },
    }


def kb_lexical_search_index_definition() -> dict:
    """Search (Lucene) index for the lexical branch: ``chunk_text`` and its heading path."""
    return {
        "name": KB_LEXICAL_INDEX_NAME,
        "type": "search",
        "definition": {
            "mappings": {
                "dynamic": False,
                "fields": {
                    "chunk_text": {"type": "string"},
                    "heading_path": {"type": "string"},
                    # token (not string) so ``in`` matches ids exactly
                    "document_id": {"type": "token"},
                },
            }
        },
    }
