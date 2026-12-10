"""Tests for Phase 5 query processing."""

import pytest

from backend.search_engine.query import ProcessedQuery, QueryProcessor


@pytest.fixture
def processor():
    return QueryProcessor()


def test_process_ordinary_text_query(processor):
    result = processor.process("Python search engine")

    assert result == ProcessedQuery(
        raw_query="Python search engine",
        tokens=["python", "search", "engine"],
        unique_tokens=["python", "search", "engine"],
    )


def test_repeated_terms_keep_token_order_and_unique_first_occurrence(processor):
    result = processor.process("Python search python engine search")

    assert result.tokens == ["python", "search", "python", "engine", "search"]
    assert result.unique_tokens == ["python", "search", "engine"]


def test_process_preserves_technical_terms(processor):
    result = processor.process("C++ C# O(n)")

    assert result.tokens == ["c++", "c#", "o(n)"]


def test_process_empty_string(processor):
    assert processor.process("") == ProcessedQuery("", [], [])


def test_process_whitespace_only_query_preserves_raw_query(processor):
    raw_query = " \t\n "

    assert processor.process(raw_query) == ProcessedQuery(raw_query, [], [])


@pytest.mark.parametrize("query", [None, 42, ["python"]])
def test_process_rejects_non_string_input(processor, query):
    with pytest.raises(TypeError, match="query must be a string"):
        processor.process(query)


def test_process_preserves_original_query(processor):
    raw_query = "  PYTHON   C++  "

    assert processor.process(raw_query).raw_query == raw_query


def test_normalize_uses_tokenizer_technical_spacing_and_preserves_prefix_text(processor):
    assert processor.normalize(" C ++ ") == "c++"
    assert processor.normalize("C #") == "c#"
    assert processor.normalize("Node.js") == "node.js"
    assert processor.normalize("Binary Tree") == "binary tree"
    assert processor.normalize("binar") == "binar"
    assert processor.normalize("  \t ") == ""
