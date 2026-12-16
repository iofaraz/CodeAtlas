from __future__ import annotations

import pytest

from scripts.benchmark_dynamic_submissions import (
    _initialize_fixture,
    acceptance_passed,
    measure_submission_visibility,
    prepare_full_corpus_root,
    percentile,
    summarize_latencies_ms,
    summarize_submission_samples,
    unique_searchable_term,
    verify_visibility,
)
from search_engine.preprocessing.normalizer import normalize_text
from search_engine.preprocessing.tokenizer import tokenize


def test_percentile_uses_nearest_rank_for_submission_samples() -> None:
    values = [0.004, 0.001, 0.003, 0.002]

    assert percentile(values, .50) == .002
    assert percentile(values, .95) == .004
    assert percentile(values, .99) == .004


def test_stage_summary_counts_only_submissions_with_that_measurement() -> None:
    submissions = [
        {"total": .001, "term_reservation": .0002},
        {"total": .002, "term_reservation": .0004},
        {"total": .003},
        {"total": .004, "term_reservation": .0008},
    ]

    total = summarize_submission_samples(submissions, "total")
    term = summarize_submission_samples(submissions, "term_reservation")

    assert total["sample_count"] == 4
    assert total["p50_ms"] == 2
    assert total["p95_ms"] == 4
    assert total["p99_ms"] == 4
    assert total["max_ms"] == 4
    assert term["sample_count"] == 3
    assert term["p50_ms"] == .4
    assert term["p95_ms"] == .8
    assert term["p99_ms"] == .8
    assert term["max_ms"] == .8


def test_percentile_rejects_empty_or_invalid_input() -> None:
    with pytest.raises(ValueError):
        percentile([], .95)
    with pytest.raises(ValueError):
        percentile([1.0], 1.1)


def test_empty_metric_reports_zero_samples_without_percentiles() -> None:
    assert summarize_submission_samples([{"total": .01}], "missing") == {
        "sample_count": 0,
        "p50_ms": None,
        "p95_ms": None,
        "p99_ms": None,
        "max_ms": None,
    }


def test_latency_summary_reports_median_and_nearest_rank_p95() -> None:
    summary = summarize_latencies_ms([.001, .002, .003, .004])

    assert summary == {
        "sample_count": 4,
        "p50_ms": 2,
        "p95_ms": 4,
        "max_ms": 4,
    }


def test_full_corpus_snapshot_copies_required_base_artifacts(tmp_path) -> None:
    source = tmp_path / "source"
    destination = tmp_path / "destination"
    _initialize_fixture(source)

    count = prepare_full_corpus_root(source, destination)

    assert count == 20
    assert (destination / "data/processed/documents.jsonl").is_file()
    assert (destination / "indexes/lexicon/lexicon.jsonl").is_file()


def test_fixture_refuses_to_overwrite_existing_data(tmp_path) -> None:
    root = tmp_path / "existing"
    root.mkdir()
    sentinel = root / "keep.txt"
    sentinel.write_text("existing data", encoding="utf-8")

    with pytest.raises(ValueError, match="empty disposable directory"):
        _initialize_fixture(root)

    assert sentinel.read_text(encoding="utf-8") == "existing data"


def test_benchmark_term_is_deterministic_and_matches_app_tokenization() -> None:
    term = unique_searchable_term(12)

    assert term == "benchmarkterm000012"
    assert normalize_text(term) == term
    assert tokenize(term) == [term]
    assert unique_searchable_term(12) == term
    assert unique_searchable_term(13) != term


def test_older_autocomplete_suggestion_cannot_satisfy_new_document_probe() -> None:
    with pytest.raises(RuntimeError, match="expected term"):
        verify_visibility(True, "benchmarkterm000002", ["benchmarkterm000001"])


def test_exact_expected_autocomplete_term_is_required() -> None:
    verify_visibility(
        True,
        "benchmarkterm000002",
        ["benchmarkterm000001", "benchmarkterm000002"],
    )


@pytest.mark.parametrize(
    ("keyword_found", "suggestions", "message"),
    [
        (True, [], "autocomplete"),
        (False, ["benchmarkterm000002"], "keyword"),
    ],
)
def test_missing_visibility_probe_fails(keyword_found, suggestions, message) -> None:
    sample = {}
    with pytest.raises(RuntimeError, match=message):
        measure_submission_visibility(
            sample,
            lambda: object(),
            lambda _outcome: keyword_found,
            lambda _outcome: suggestions,
            "benchmarkterm000002",
        )
    assert "end_to_end_visibility_latency" not in sample


def test_end_to_end_timer_includes_submission_and_both_probes() -> None:
    now = [0.0]
    sample = {}

    def submit():
        now[0] += 50.0
        return object()

    def keyword_probe(_outcome):
        now[0] += 5.0
        return True

    def autocomplete_probe(_outcome):
        now[0] += 10.0
        return ["benchmarkterm000002"]

    measure_submission_visibility(
        sample,
        submit,
        keyword_probe,
        autocomplete_probe,
        "benchmarkterm000002",
        clock=lambda: now[0],
    )

    assert sample["submission_latency"] == 50.0
    assert sample["keyword_visibility"] == 5.0
    assert sample["autocomplete_visibility"] == 10.0
    assert sample["end_to_end_visibility_latency"] == 65.0
    assert sample["keyword_visible"] is True
    assert sample["autocomplete_visible"] is True


def test_50_second_submission_plus_15_second_visibility_fails_acceptance() -> None:
    sample = {}
    now = [0.0]

    def submit():
        now[0] += 50.0
        return object()

    def keyword_probe(_outcome):
        now[0] += 5.0
        return True

    def autocomplete_probe(_outcome):
        now[0] += 10.0
        return ["benchmarkterm000000"]

    measure_submission_visibility(
        sample,
        submit,
        keyword_probe,
        autocomplete_probe,
        "benchmarkterm000000",
        clock=lambda: now[0],
    )
    sample["status"] = "success"

    assert not acceptance_passed([sample], required_successes=1)


def test_acceptance_uses_end_to_end_p99_not_submission_p99() -> None:
    samples = [
        {
            "status": "success",
            "submission_latency": 1.0,
            "end_to_end_visibility_latency": 61.0,
            "keyword_visible": True,
            "autocomplete_visible": True,
        }
    ]

    assert not acceptance_passed(samples, required_successes=1)


def test_acceptance_requires_both_visibility_results_for_every_sample() -> None:
    sample = {
        "status": "success",
        "submission_latency": 1.0,
        "end_to_end_visibility_latency": 1.1,
        "keyword_visible": True,
        "autocomplete_visible": False,
    }

    assert not acceptance_passed([sample], required_successes=1)
