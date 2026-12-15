"""Tests for Phase 5 candidate retrieval."""

import pytest

from backend.search_engine.indexing.barrels import BarrelMetadata
from backend.search_engine.query import QueryTerm
from backend.search_engine.search import (
    CandidateDocument,
    CandidatePosting,
    CandidateRetriever,
)


class FakeStorage:
    """In-memory barrel loader that records its calls."""

    def __init__(self, loaded_barrels):
        self.loaded_barrels = loaded_barrels
        self.calls = []

    def load_barrels_for_terms(self, term_ids, metadata):
        self.calls.append((term_ids, metadata))
        return self.loaded_barrels


def term(term_id):
    return QueryTerm(str(term_id), term_id, 1)


def record(term_id, *postings):
    return {"term_id": term_id, "postings": list(postings)}


def posting(doc_id, title_tf=0, body_tf=0, tag_tf=0):
    return {
        "doc_id": doc_id,
        "title_tf": title_tf,
        "body_tf": body_tf,
        "tag_tf": tag_tf,
    }


@pytest.fixture
def retriever():
    return CandidateRetriever()


@pytest.fixture
def metadata():
    return BarrelMetadata(barrel_capacity=10)


def retrieve(retriever, query_terms, loaded_barrels, metadata):
    storage = FakeStorage(loaded_barrels)
    candidates = retriever.retrieve(query_terms, storage, metadata)
    return candidates, storage


def test_one_query_term_returns_multiple_documents(retriever, metadata):
    candidates, storage = retrieve(
        retriever,
        [term(2)],
        {0: [record(2, posting(8, title_tf=1)), record(2, posting(3, body_tf=2))]},
        metadata,
    )

    assert candidates == [
        CandidateDocument(3, [CandidatePosting(2, 0, 2, 0)]),
        CandidateDocument(8, [CandidatePosting(2, 1, 0, 0)]),
    ]
    assert len(storage.calls) == 1
    assert storage.calls[0][0] == [2]


def test_multiple_query_terms_aggregate_for_same_document(retriever, metadata):
    candidates, _ = retrieve(
        retriever,
        [term(2), term(1)],
        {
            0: [
                record(2, posting(5, title_tf=1, tag_tf=2)),
                record(1, posting(5, body_tf=3)),
            ]
        },
        metadata,
    )

    assert candidates == [
        CandidateDocument(
            5,
            [
                CandidatePosting(1, 0, 3, 0),
                CandidatePosting(2, 1, 0, 2),
            ],
        )
    ]


def test_multiple_query_terms_require_all_terms_by_default(retriever, metadata):
    candidates, _ = retrieve(
        retriever,
        [term(1), term(2)],
        {
            0: [
                record(1, posting(4, title_tf=1), posting(7, title_tf=1)),
                record(2, posting(7, body_tf=1), posting(9, body_tf=2)),
            ]
        },
        metadata,
    )

    assert [candidate.doc_id for candidate in candidates] == [7]
    assert [match.term_id for match in candidates[0].matches] == [1, 2]


def test_four_term_query_excludes_three_term_document(retriever, metadata):
    storage = FakeStorage(
        {
            0: [
                record(1, posting(10, body_tf=1), posting(20, body_tf=1)),
                record(2, posting(10, body_tf=1), posting(20, body_tf=1)),
                record(3, posting(10, body_tf=1), posting(20, body_tf=1)),
                record(4, posting(20, body_tf=1)),
            ]
        }
    )
    candidates = retriever.retrieve(
        [term(1), term(2), term(3), term(4)], storage, metadata
    )

    assert [candidate.doc_id for candidate in candidates] == [20]
    assert [match.term_id for match in candidates[0].matches] == [1, 2, 3, 4]


def test_or_retrieval_is_available_when_require_all_terms_is_false(retriever, metadata):
    storage = FakeStorage(
        {
            0: [
                record(1, posting(4, title_tf=1)),
                record(2, posting(9, body_tf=2)),
            ]
        }
    )
    candidates = retriever.retrieve(
        [term(1), term(2)], storage, metadata, require_all_terms=False
    )

    assert [candidate.doc_id for candidate in candidates] == [4, 9]


def test_terms_sharing_a_barrel_are_loaded_in_one_call(retriever, metadata):
    candidates, storage = retrieve(
        retriever,
        [term(2), term(7)],
        {0: [record(2, posting(1)), record(7, posting(1))]},
        metadata,
    )

    assert len(storage.calls) == 1
    assert storage.calls[0] == ([2, 7], metadata)
    assert len(candidates[0].matches) == 2


def test_unrequested_terms_in_loaded_barrel_are_ignored(retriever, metadata):
    candidates, _ = retrieve(
        retriever,
        [term(2)],
        {0: [record(1, posting(3)), record(2, posting(4, body_tf=1))]},
        metadata,
    )

    assert candidates == [
        CandidateDocument(4, [CandidatePosting(2, 0, 1, 0)])
    ]


def test_duplicate_term_ids_do_not_duplicate_matches(retriever, metadata):
    candidates, storage = retrieve(
        retriever,
        [term(3), term(3)],
        {0: [record(3, posting(7, title_tf=2))]},
        metadata,
    )

    assert storage.calls[0][0] == [3]
    assert candidates == [
        CandidateDocument(7, [CandidatePosting(3, 2, 0, 0)])
    ]


def test_candidates_and_matches_are_sorted(retriever, metadata):
    candidates, _ = retrieve(
        retriever,
        [term(8), term(2), term(5)],
        {
            0: [
                record(8, posting(9), posting(2)),
                record(5, posting(9), posting(2)),
                record(2, posting(9), posting(2)),
            ]
        },
        metadata,
    )

    assert [candidate.doc_id for candidate in candidates] == [2, 9]
    assert [match.term_id for match in candidates[0].matches] == [2, 5, 8]
    assert [match.term_id for match in candidates[1].matches] == [2, 5, 8]


def test_empty_query_does_not_call_storage(retriever, metadata):
    storage = FakeStorage({0: [record(1, posting(1))]})

    assert retriever.retrieve([], storage, metadata) == []
    assert storage.calls == []


def test_preserves_all_term_frequency_fields(retriever, metadata):
    candidates, _ = retrieve(
        retriever,
        [term(4)],
        {0: [record(4, posting(6, title_tf=2, body_tf=3, tag_tf=4))]},
        metadata,
    )

    assert candidates[0].matches == [CandidatePosting(4, 2, 3, 4)]


@pytest.mark.parametrize(
    "query_terms, storage, metadata_arg",
    [
        (None, FakeStorage({}), BarrelMetadata(10)),
        (["not a query term"], FakeStorage({}), BarrelMetadata(10)),
        ([], object(), BarrelMetadata(10)),
        ([], FakeStorage({}), None),
    ],
)
def test_invalid_inputs_raise_type_error(
    retriever, query_terms, storage, metadata_arg
):
    with pytest.raises(TypeError):
        retriever.retrieve(query_terms, storage, metadata_arg)
