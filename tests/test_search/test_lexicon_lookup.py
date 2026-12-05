"""Tests for Phase 5 query-term lexicon lookup."""

import pytest

from backend.search_engine.indexing.lexicon import Lexicon
from backend.search_engine.query import (
    LexiconLookup,
    ProcessedQuery,
    QueryProcessor,
    QueryTerm,
)


@pytest.fixture
def lexicon():
    return Lexicon.build(
        [
            {
                "doc_id": 1,
                "title_tokens": ["alpha", "beta"],
                "body_tokens": [],
                "tag_tokens": [],
            },
            {
                "doc_id": 2,
                "title_tokens": ["beta", "gamma"],
                "body_tokens": [],
                "tag_tokens": [],
            },
        ]
    )


@pytest.fixture
def lookup():
    return LexiconLookup()


def resolved_terms(lookup, lexicon, query):
    processed_query = QueryProcessor().process(query)
    return lookup.resolve(processed_query, lexicon)


def test_resolves_all_existing_terms_with_document_frequencies(lookup, lexicon):
    results = resolved_terms(lookup, lexicon, "alpha beta gamma")

    assert results == [
        QueryTerm("alpha", lexicon.get_term_id("alpha"), 1),
        QueryTerm("beta", lexicon.get_term_id("beta"), 2),
        QueryTerm("gamma", lexicon.get_term_id("gamma"), 1),
    ]


def test_ignores_unknown_terms(lookup, lexicon):
    assert resolved_terms(lookup, lexicon, "missing") == []


def test_resolves_mixed_known_and_unknown_terms_in_query_order(lookup, lexicon):
    results = resolved_terms(lookup, lexicon, "gamma missing alpha")

    assert [result.term for result in results] == ["gamma", "alpha"]


def test_preserves_unique_token_order(lookup, lexicon):
    processed_query = ProcessedQuery(
        raw_query="gamma alpha beta",
        tokens=["gamma", "alpha", "beta"],
        unique_tokens=["gamma", "alpha", "beta"],
    )

    assert [
        result.term for result in lookup.resolve(processed_query, lexicon)
    ] == ["gamma", "alpha", "beta"]


def test_repeated_query_terms_are_resolved_once(lookup, lexicon):
    results = resolved_terms(lookup, lexicon, "beta beta alpha beta")

    assert [result.term for result in results] == ["beta", "alpha"]
    assert len(results) == 2


def test_empty_query_returns_no_terms(lookup, lexicon):
    assert resolved_terms(lookup, lexicon, "") == []


@pytest.mark.parametrize(
    "processed_query, lexicon_arg",
    [
        (None, Lexicon.build([])),
        (ProcessedQuery("", [], []), None),
        ("not a processed query", Lexicon.build([])),
        (ProcessedQuery("", [], []), object()),
    ],
)
def test_resolve_rejects_invalid_input_types(lookup, processed_query, lexicon_arg):
    with pytest.raises(TypeError):
        lookup.resolve(processed_query, lexicon_arg)
