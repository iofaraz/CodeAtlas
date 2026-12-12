"""Tests for versioned dynamic Lexicon snapshots."""

import json

import pytest

from search_engine.autocomplete.autocomplete_service import AutocompleteService
from search_engine.dynamic_state import DynamicStateStore
from search_engine.indexing.delta_lexicon import (
    BASE_DF_DELTA_FILENAME,
    DELTA_LEXICON_FILENAME,
    BaseTermDfDelta,
    CombinedLexicon,
    DeltaLexicon,
    DeltaLexiconFormatError,
    DeltaLexiconTerm,
)
from search_engine.indexing.lexicon import Lexicon
from search_engine.query import LexiconLookup, QueryProcessor


def _base_lexicon():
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
                "title_tokens": ["beta"],
                "body_tokens": [],
                "tag_tokens": [],
            },
        ]
    )


def _snapshot(generation="g2"):
    base = _base_lexicon()
    delta = DeltaLexicon(
        generation,
        [
            DeltaLexiconTerm(5, "zulu", 2),
            DeltaLexiconTerm(9, "aardvark", 1),
        ],
    )
    df_delta = BaseTermDfDelta.from_document_terms(
        generation,
        [
            (100, [base.get_term_id("alpha"), base.get_term_id("alpha")]),
            (101, [base.get_term_id("beta")]),
        ],
    )
    return base, delta, df_delta


def test_delta_lexicon_accepts_id_gaps_and_non_alphabetical_id_order(tmp_path):
    delta = DeltaLexicon(
        "gen-4",
        [DeltaLexiconTerm(12, "zulu", 2), DeltaLexiconTerm(20, "aardvark", 1)],
    )
    path = delta.save(tmp_path / "delta.jsonl")

    loaded = DeltaLexicon.load(path, expected_generation_id="gen-4")
    assert [(row.term_id, row.term) for row in loaded.records] == [
        (12, "zulu"),
        (20, "aardvark"),
    ]


@pytest.mark.parametrize(
    "rows, message",
    [
        ([{"term_id": 4, "term": "Foo", "df": 1}], "normalized"),
        (
            [
                {"term_id": 4, "term": "foo", "df": 1},
                {"term_id": 4, "term": "bar", "df": 1},
            ],
            "strictly increasing",
        ),
        (
            [
                {"term_id": 4, "term": "foo", "df": 1},
                {"term_id": 7, "term": "foo", "df": 1},
            ],
            "duplicate normalized term",
        ),
        ([{"term_id": 4, "term": "foo", "df": 0}], "positive integer"),
        ([{"term_id": True, "term": "foo", "df": 1}], "positive integer"),
        ([{"term_id": 4, "term": "foo", "df": True}], "positive integer"),
        ([{"term_id": 4, "term": "foo", "df": 1, "reserved": True}], "exactly"),
    ],
)
def test_delta_lexicon_rejects_malformed_records(tmp_path, rows, message):
    path = tmp_path / "delta.jsonl"
    path.write_text(
        json.dumps(
            {
                "format": "codeatlas-delta-lexicon",
                "version": 1,
                "generation_id": "g1",
            }
        )
        + "\n"
        + "\n".join(json.dumps(row) for row in rows)
        + "\n",
        encoding="utf-8",
    )
    with pytest.raises(DeltaLexiconFormatError, match=message):
        DeltaLexicon.load(path)


def test_delta_lexicon_rejects_unsupported_version_and_unrequested_generation(tmp_path):
    path = tmp_path / "delta.jsonl"
    path.write_text(
        json.dumps(
            {
                "format": "codeatlas-delta-lexicon",
                "version": 99,
                "generation_id": "g1",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    with pytest.raises(DeltaLexiconFormatError, match="unsupported format version"):
        DeltaLexicon.load(path)

    DeltaLexicon("g1", []).save(path)
    with pytest.raises(DeltaLexiconFormatError, match="does not match"):
        DeltaLexicon.load(path, expected_generation_id="g2")


def test_combined_lexicon_resolves_base_delta_and_df_increments():
    base, delta, df_delta = _snapshot()
    combined = CombinedLexicon(base, delta, df_delta)

    assert combined.get_term_id(" ALPHA ") == base.get_term_id("alpha")
    assert combined.get_term_id("zulu") == 5
    assert combined.get_term(9) == "aardvark"
    assert combined.get_document_frequency(base.get_term_id("alpha")) == 2
    assert combined.get_document_frequency(base.get_term_id("beta")) == 3
    assert combined.get_document_frequency(5) == 2
    assert combined.get_term_id("unknown") is None
    assert combined.get_term(0) is None
    assert combined.get_document_frequency(1000) is None


def test_base_df_delta_counts_distinct_terms_once_per_document(tmp_path):
    base, delta, _ = _snapshot()
    records = BaseTermDfDelta.from_document_terms(
        "g2",
        [(50, [base.get_term_id("alpha"), base.get_term_id("alpha")])],
    )
    path = records.save(tmp_path / BASE_DF_DELTA_FILENAME)
    loaded = BaseTermDfDelta.load(path, expected_generation_id="g2")

    assert loaded.increments == {base.get_term_id("alpha"): 1}
    assert CombinedLexicon(base, delta, loaded).get_document_frequency(1) == 2


@pytest.mark.parametrize(
    "records, message",
    [
        ([{"term_id": 1, "doc_id": 3, "increment": -1}], "positive integer"),
        ([{"term_id": 1, "doc_id": 3, "increment": 0}], "positive integer"),
        ([{"term_id": 1, "doc_id": 3, "increment": 2}], "exactly one increment"),
        (
            [
                {"term_id": 1, "doc_id": 3, "increment": 1},
                {"term_id": 1, "doc_id": 3, "increment": 1},
            ],
            "more than once",
        ),
    ],
)
def test_base_df_delta_rejects_invalid_or_duplicate_increments(tmp_path, records, message):
    path = tmp_path / "base-df.jsonl"
    path.write_text(
        json.dumps(
            {
                "format": "codeatlas-base-term-df-delta",
                "version": 1,
                "generation_id": "g1",
            }
        )
        + "\n"
        + "\n".join(json.dumps(row) for row in records)
        + "\n",
        encoding="utf-8",
    )
    with pytest.raises(DeltaLexiconFormatError, match=message):
        BaseTermDfDelta.load(path)


def test_combined_iteration_is_alphabetical_and_autocomplete_uses_combined_df():
    combined = CombinedLexicon(*_snapshot())

    assert list(combined.iter_terms()) == [
        ("aardvark", 1),
        ("alpha", 2),
        ("beta", 3),
        ("zulu", 2),
    ]
    service = AutocompleteService.from_combined_lexicon(combined)
    assert service.suggest("a", limit=10) == ["alpha", "aardvark"]
    assert service.suggest("b", limit=10) == ["beta"]


def test_keyword_query_lookup_accepts_the_combined_read_interface():
    combined = CombinedLexicon(*_snapshot())
    processed = QueryProcessor().process("zulu alpha")

    results = LexiconLookup().resolve(processed, combined)
    assert [(row.term, row.term_id, row.document_frequency) for row in results] == [
        ("zulu", 5, 2),
        ("alpha", 1, 2),
    ]


def test_reserved_allocator_terms_are_not_visible_until_in_delta_snapshot(tmp_path):
    root = tmp_path / "root"
    document = {
        "doc_id": 1,
        "title": "Base",
        "body": "Document",
        "tags": [],
        "title_tokens": ["base"],
        "body_tokens": ["document"],
        "tag_tokens": [],
        "normalized_title": "base",
        "normalized_body": "document",
    }
    docs_path = root / "data" / "processed" / "documents.jsonl"
    docs_path.parent.mkdir(parents=True)
    docs_path.write_text(json.dumps(document) + "\n", encoding="utf-8")
    base = Lexicon.build([document])
    base.save(root)
    allocator = DynamicStateStore(root)
    reserved = allocator.reserve_term_ids(["hidden"])["hidden"]

    combined = CombinedLexicon(base, DeltaLexicon("g1", []), BaseTermDfDelta("g1", []))
    assert allocator.get_allocated_term_id("hidden") == reserved
    assert combined.get_term_id("hidden") is None


def test_generation_loader_uses_only_explicit_snapshot_artifacts(tmp_path):
    base = _base_lexicon()
    gen_one = tmp_path / "generations" / "g1"
    gen_two = tmp_path / "generations" / "g2"
    gen_one.mkdir(parents=True)
    gen_two.mkdir(parents=True)
    DeltaLexicon("g1", [DeltaLexiconTerm(5, "one", 1)]).save(
        gen_one / DELTA_LEXICON_FILENAME
    )
    BaseTermDfDelta("g1", []).save(gen_one / BASE_DF_DELTA_FILENAME)
    DeltaLexicon("g2", [DeltaLexiconTerm(5, "two", 1)]).save(
        gen_two / DELTA_LEXICON_FILENAME
    )
    BaseTermDfDelta("g2", []).save(gen_two / BASE_DF_DELTA_FILENAME)

    first = CombinedLexicon.load(base, gen_one, generation_id="g1")
    second = CombinedLexicon.load(base, gen_two, generation_id="g2")
    assert first.get_term_id("one") == 5
    assert first.get_term_id("two") is None
    assert second.get_term_id("two") == 5
    assert second.get_term_id("one") is None
    with pytest.raises(DeltaLexiconFormatError, match="does not match"):
        CombinedLexicon.load(base, gen_one, generation_id="g2")


def test_combined_lexicon_rejects_cross_layer_id_and_term_conflicts():
    base = _base_lexicon()
    df = BaseTermDfDelta("g1", [])
    with pytest.raises(DeltaLexiconFormatError, match="conflicting term ID"):
        CombinedLexicon(base, DeltaLexicon("g1", [DeltaLexiconTerm(2, "extra", 1)]), df)
    with pytest.raises(DeltaLexiconFormatError, match="duplicate normalized term"):
        CombinedLexicon(base, DeltaLexicon("g1", [DeltaLexiconTerm(5, "beta", 1)]), df)
    with pytest.raises(DeltaLexiconFormatError, match="non-base term ID"):
        CombinedLexicon(
            base,
            DeltaLexicon("g1", []),
            BaseTermDfDelta.from_document_terms("g1", [(20, [5])]),
        )


def test_delta_lexicon_round_trip_paths_are_distinct_generation_artifacts(tmp_path):
    delta, df_delta = DeltaLexicon("g1", []), BaseTermDfDelta("g1", [])
    delta.save(tmp_path / DELTA_LEXICON_FILENAME)
    df_delta.save(tmp_path / BASE_DF_DELTA_FILENAME)
    assert DeltaLexicon.load(tmp_path / DELTA_LEXICON_FILENAME).generation_id == "g1"
    assert BaseTermDfDelta.load(tmp_path / BASE_DF_DELTA_FILENAME).generation_id == "g1"
