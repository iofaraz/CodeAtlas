"""Tests for Phase 5 TF-IDF ranking."""

import math

import pytest

from backend.search_engine.query import QueryTerm
from backend.search_engine.search import (
    CandidateDocument,
    CandidatePosting,
    RankedDocument,
    Ranker,
)


def candidate(doc_id, *postings):
    return CandidateDocument(doc_id, list(postings))


def posting(term_id, title_tf=0, body_tf=0, tag_tf=0):
    return CandidatePosting(term_id, title_tf, body_tf, tag_tf)


def query_term(term_id, document_frequency):
    return QueryTerm(str(term_id), term_id, document_frequency)


def test_idf_uses_approved_formula():
    result = Ranker().rank(
        [candidate(1, posting(1, body_tf=1))],
        [query_term(1, 1)],
        total_documents=9,
    )

    assert result == [RankedDocument(1, math.log(5) + 1)]


def test_weighted_tf_uses_default_field_weights():
    result = Ranker().rank(
        [candidate(1, posting(1, title_tf=2, body_tf=3, tag_tf=4))],
        [query_term(1, 5)],
        total_documents=5,
    )

    expected_tf = (
        3 * (1 + math.log(2))
        + (1 + math.log(3))
        + 2 * (1 + math.log(4))
    )
    assert result == [RankedDocument(1, expected_tf)]


def test_combines_contributions_from_multiple_query_terms():
    result = Ranker().rank(
        [candidate(1, posting(1, title_tf=1), posting(2, body_tf=2))],
        [query_term(1, 1), query_term(2, 5)],
        total_documents=10,
    )
    expected_score = (
        3 * (math.log(11 / 2) + 1)
        + (1 + math.log(2)) * (math.log(11 / 6) + 1)
    )

    assert result == [RankedDocument(1, expected_score)]


@pytest.mark.parametrize(
    "posting_fields, expected_score",
    [
        ({"title_tf": 1}, 3.0),
        ({"body_tf": 1}, 1.0),
        ({"tag_tf": 1}, 2.0),
    ],
)
def test_default_weights_apply_to_each_field(posting_fields, expected_score):
    result = Ranker().rank(
        [candidate(1, posting(1, **posting_fields))],
        [query_term(1, 1)],
        total_documents=1,
    )

    assert result == [RankedDocument(1, expected_score)]


def test_custom_field_weights():
    result = Ranker(title_weight=0.5, body_weight=2, tag_weight=4).rank(
        [candidate(1, posting(1, title_tf=2, body_tf=3, tag_tf=4))],
        [query_term(1, 1)],
        total_documents=1,
    )

    expected_tf = (
        0.5 * (1 + math.log(2))
        + 2 * (1 + math.log(3))
        + 4 * (1 + math.log(4))
    )
    assert result == [RankedDocument(1, expected_tf)]


def test_sorts_by_descending_score():
    results = Ranker().rank(
        [
            candidate(1, posting(1, body_tf=1)),
            candidate(2, posting(1, title_tf=1)),
        ],
        [query_term(1, 1)],
        total_documents=1,
    )

    assert [result.doc_id for result in results] == [2, 1]


def test_equal_scores_are_tied_by_ascending_document_id():
    results = Ranker().rank(
        [candidate(9, posting(1, body_tf=1)), candidate(2, posting(1, body_tf=1))],
        [query_term(1, 1)],
        total_documents=1,
    )

    assert results == [RankedDocument(2, 1.0), RankedDocument(9, 1.0)]


def test_community_score_and_views_contribute_to_keyword_ranking():
    candidates = [
        candidate(1, posting(1, body_tf=1)),
        candidate(2, posting(1, body_tf=1)),
    ]

    results = Ranker().rank(
        candidates,
        [query_term(1, 1)],
        total_documents=10,
        metadata_by_doc_id={
            1: {"score": 0, "view_count": 0},
            2: {"score": 20, "view_count": 1000},
        },
    )

    assert [result.doc_id for result in results] == [2, 1]
    assert results[0].score > results[1].score


def test_sublinear_tf_keeps_title_matches_ahead_of_repetition_in_a_long_body():
    exact_title = candidate(1, posting(1, title_tf=1), posting(2, title_tf=1))
    repeated_body = candidate(2, posting(1, body_tf=6), posting(2, body_tf=6))

    results = Ranker().rank(
        [repeated_body, exact_title],
        [query_term(1, 2), query_term(2, 2)],
        total_documents=10,
    )

    assert [result.doc_id for result in results] == [1, 2]


def test_limit_is_applied_after_sorting():
    results = Ranker().rank(
        [
            candidate(1, posting(1, body_tf=1)),
            candidate(2, posting(1, title_tf=1)),
            candidate(3, posting(1, tag_tf=1)),
        ],
        [query_term(1, 1)],
        total_documents=1,
        limit=2,
    )

    assert [result.doc_id for result in results] == [2, 3]


@pytest.mark.parametrize(
    "candidates, query_terms",
    [
        ([], [query_term(1, 1)]),
        ([candidate(1, posting(1, body_tf=1))], []),
    ],
)
def test_empty_candidates_or_query_terms_return_empty(candidates, query_terms):
    assert Ranker().rank(candidates, query_terms, total_documents=1) == []


def test_ignores_candidates_without_matching_postings():
    results = Ranker().rank(
        [
            candidate(1, posting(2, body_tf=10)),
            candidate(2),
        ],
        [query_term(1, 1)],
        total_documents=1,
    )

    assert results == []


@pytest.mark.parametrize(
    "weight",
    [
        pytest.param(True, id="bool"),
        pytest.param(-1, id="negative"),
        pytest.param("1", id="non-numeric"),
        pytest.param(float("nan"), id="nan"),
        pytest.param(float("inf"), id="infinite"),
    ],
)
def test_rejects_invalid_weights(weight):
    with pytest.raises((TypeError, ValueError)):
        Ranker(title_weight=weight)


@pytest.mark.parametrize(
    "total_documents",
    [
        pytest.param(True, id="bool"),
        pytest.param(1.5, id="non-integer"),
        pytest.param(0, id="zero"),
        pytest.param(-1, id="negative"),
    ],
)
def test_rejects_invalid_total_document_counts(total_documents):
    with pytest.raises((TypeError, ValueError)):
        Ranker().rank([], [], total_documents)


@pytest.mark.parametrize(
    "document_frequency",
    [
        pytest.param(True, id="bool"),
        pytest.param(1.5, id="non-integer"),
        pytest.param(0, id="zero"),
        pytest.param(-1, id="negative"),
        pytest.param(3, id="exceeds-total"),
    ],
)
def test_rejects_invalid_document_frequencies(document_frequency):
    with pytest.raises((TypeError, ValueError)):
        Ranker().rank(
            [],
            [query_term(1, document_frequency)],
            total_documents=2,
        )


@pytest.mark.parametrize(
    "limit",
    [
        pytest.param(True, id="bool"),
        pytest.param(1.5, id="non-integer"),
        pytest.param(0, id="zero"),
        pytest.param(-1, id="negative"),
    ],
)
def test_rejects_invalid_limits(limit):
    with pytest.raises((TypeError, ValueError)):
        Ranker().rank([], [], total_documents=1, limit=limit)


def test_zero_weights_keep_matching_candidates_with_zero_score():
    results = Ranker(title_weight=0, body_weight=0, tag_weight=0).rank(
        [candidate(2, posting(1, title_tf=4, body_tf=3, tag_tf=2))],
        [query_term(1, 1)],
        total_documents=1,
    )

    assert results == [RankedDocument(2, 0.0)]
