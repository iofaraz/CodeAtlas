"""Benchmark real Phase 8 submissions against a disposable local fixture.

Example (PowerShell):
  backend/.venv/Scripts/python.exe scripts/benchmark_dynamic_submissions.py `
    --root "$env:TEMP/CodeAtlas-benchmark" `
    --count 1000 --warmup 5 --body-bytes 256

The root must be empty. The benchmark creates a deterministic 20-document base
corpus there and retains the generated fixture for inspection. It also makes a
disposable hard-linked (or copied) base snapshot from --corpus-root for real
corpus insertion measurements. It never mutates either source root. Each
measured fixture insert is searched by its unique normalized term, then queried
through autocomplete for that exact term. The report separates first-request,
warmed, concurrent, and full-corpus insertion measurements.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import ctypes
import json
import math
import os
import platform
import shutil
import sqlite3
import sys
import time
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "backend"))

from search_engine.autocomplete.autocomplete_service import GenerationAwareAutocompleteService  # noqa: E402
from search_engine.dynamic_state import DynamicStateStore  # noqa: E402
from search_engine.indexing.generation_publication import GenerationPublisher  # noqa: E402
from search_engine.preprocessing.submission import validate_submission  # noqa: E402
from search_engine.preprocessing.pipeline import document_to_dict  # noqa: E402
from search_engine.preprocessing.submission import preprocess_submission  # noqa: E402
from search_engine.indexing.lexicon import Lexicon  # noqa: E402
from search_engine.indexing.barrels import BarrelMetadata  # noqa: E402
from search_engine.preprocessing.normalizer import normalize_text  # noqa: E402
from search_engine.preprocessing.tokenizer import tokenize  # noqa: E402
from search_engine.query import LexiconLookup, QueryProcessor  # noqa: E402
from search_engine import submission_service as submission_service_module  # noqa: E402
from search_engine.submission_service import DocumentSubmissionService  # noqa: E402
from search_engine.search import (  # noqa: E402
    CandidateRetriever,
    DocumentStore,
    Ranker,
    ResultHydrator,
    SearchService,
)


STAGES = (
    "validation_and_preparation",
    "submission_claim_and_document_id_reservation",
    "term_id_reservation",
    "delta_generation",
    "artifact_validation_and_publication",
)


def percentile(values: list[float], fraction: float) -> float:
    """Nearest-rank percentile (rank=ceil(q*n)); values are seconds."""
    if not values:
        raise ValueError("percentile requires at least one sample")
    if not 0 <= fraction <= 1:
        raise ValueError("fraction must be between zero and one")
    ordered = sorted(values)
    rank = max(1, math.ceil(fraction * len(ordered)))
    return ordered[rank - 1]


def summarize_submission_samples(samples: list[dict], metric: str) -> dict:
    """Summarize exactly one metric value per submission that measured it."""
    values = [float(sample[metric]) for sample in samples if sample.get(metric) is not None]
    if not values:
        return {"sample_count": 0, "p50_ms": None, "p95_ms": None,
                "p99_ms": None, "max_ms": None}
    return {
        "sample_count": len(values),
        "p50_ms": round(percentile(values, .50) * 1000, 3),
        "p95_ms": round(percentile(values, .95) * 1000, 3),
        "p99_ms": round(percentile(values, .99) * 1000, 3),
        "max_ms": round(max(values) * 1000, 3),
    }


def summarize_latencies_ms(values: list[float]) -> dict:
    """Summarize elapsed seconds with nearest-rank percentiles."""
    if not values:
        return {"sample_count": 0, "p50_ms": None, "p95_ms": None, "max_ms": None}
    return {
        "sample_count": len(values),
        "p50_ms": round(percentile(values, .50) * 1000, 3),
        "p95_ms": round(percentile(values, .95) * 1000, 3),
        "max_ms": round(max(values) * 1000, 3),
    }


def machine_specifications() -> dict:
    """Collect available host details without requiring optional packages."""
    memory_bytes = None
    if os.name == "nt":
        class MemoryStatus(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
        status = MemoryStatus()
        status.dwLength = ctypes.sizeof(status)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            memory_bytes = int(status.ullTotalPhys)
    elif hasattr(os, "sysconf"):
        try:
            memory_bytes = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
        except (ValueError, OSError):
            pass
    return {
        "platform": platform.platform(),
        "processor": platform.processor() or "unspecified",
        "logical_cpu_count": os.cpu_count(),
        "physical_memory_bytes": memory_bytes,
    }


def prepare_full_corpus_root(source: Path, destination: Path) -> int:
    """Create a disposable base snapshot using hard links where available."""
    if destination.exists():
        raise ValueError(f"full-corpus benchmark destination already exists: {destination}")
    source_documents = source / "data" / "processed" / "documents.jsonl"
    source_lexicon = source / "indexes" / "lexicon"
    if not source_documents.is_file() or not (source_lexicon / "lexicon.jsonl").is_file():
        raise ValueError("corpus root must contain processed documents and indexes/lexicon/lexicon.jsonl")
    with source_documents.open("rb") as source:
        document_count = sum(1 for line in source if line.strip())
    destination_documents = destination / "data" / "processed" / "documents.jsonl"
    destination_documents.parent.mkdir(parents=True)
    try:
        os.link(source_documents, destination_documents)
    except OSError:
        shutil.copy2(source_documents, destination_documents)
    for source_file in source_lexicon.rglob("*"):
        if not source_file.is_file():
            continue
        target = destination / "indexes" / "lexicon" / source_file.relative_to(source_lexicon)
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.link(source_file, target)
        except OSError:
            shutil.copy2(source_file, target)
    return document_count


def benchmark_full_corpus_insertions(source: Path, destination: Path, *, repetitions: int,
                                     body: str) -> dict:
    """Measure real service insertion against a disposable copy of the corpus."""
    document_count = prepare_full_corpus_root(source, destination)
    state = DynamicStateStore(destination)
    publisher = GenerationPublisher(state)
    service = DocumentSubmissionService(state, publisher)
    samples = []
    for index in range(repetitions):
        term = unique_searchable_term(2_000_000 + index)
        started = time.perf_counter()
        outcome = service.submit({"title": f"{term} full corpus benchmark", "body": f"{term} {body}"})
        elapsed = time.perf_counter() - started
        if outcome.status_code not in (200, 201):
            raise RuntimeError(f"full-corpus insertion {index + 1} returned {outcome.status_code}")
        samples.append(elapsed)
    return {
        "base_document_count": document_count,
        "repetitions": repetitions,
        "successful_insertions": len(samples),
        "latency": summarize_latencies_ms(samples),
        "timing_boundary": "service.submit() only; base state initialization excluded",
        "disposable_root": str(destination),
    }


def unique_searchable_term(index: int) -> str:
    """Return a deterministic single token accepted by the app tokenizer."""
    if isinstance(index, bool) or not isinstance(index, int) or index < 0:
        raise ValueError("index must be a non-negative integer")
    candidate = f"benchmarkterm{index:06d}"
    normalized = normalize_text(candidate)
    if normalized != candidate or tokenize(candidate) != [candidate]:
        raise RuntimeError("benchmark term does not normalize/tokenize to one exact term")
    return candidate


def verify_visibility(keyword_found: bool, expected_term: str,
                      suggestions: list[str]) -> None:
    """Require this document in keyword results and its exact term in suggestions."""
    if not keyword_found:
        raise RuntimeError("keyword read-after-write check failed")
    if expected_term not in suggestions:
        raise RuntimeError("autocomplete read-after-write check failed for expected term")


def measure_submission_visibility(
    sample: dict,
    submit: Callable[[], object],
    keyword_probe: Callable[[object], bool],
    autocomplete_probe: Callable[[object], list[str]],
    expected_term: str,
    *,
    clock: Callable[[], float] = time.perf_counter,
):
    """Time submit plus successful keyword and exact autocomplete visibility."""
    started = clock()
    try:
        outcome = submit()
    except Exception:
        sample["submission_latency"] = clock() - started
        raise
    submission_finished = clock()
    sample["submission_latency"] = submission_finished - started

    probe_started = clock()
    keyword_found = keyword_probe(outcome)
    sample["keyword_visibility"] = clock() - probe_started

    probe_started = clock()
    suggestions = autocomplete_probe(outcome)
    sample["autocomplete_visibility"] = clock() - probe_started

    sample["keyword_visible"] = bool(keyword_found)
    sample["autocomplete_visible"] = expected_term in suggestions
    verify_visibility(
        sample["keyword_visible"],
        expected_term,
        suggestions,
    )
    sample["end_to_end_visibility_latency"] = clock() - started
    return outcome


def acceptance_passed(
    samples: list[dict],
    *,
    warmup_failures: list[dict] | None = None,
    required_successes: int = 1000,
    p99_limit_seconds: float = 60.0,
) -> bool:
    """Evaluate the contract against full end-to-end visibility samples."""
    successful = sum(sample.get("status") == "success" for sample in samples)
    failed = len(samples) - successful
    visibility = [
        float(sample["end_to_end_visibility_latency"])
        for sample in samples
        if sample.get("end_to_end_visibility_latency") is not None
    ]
    return (
        successful >= required_successes
        and failed == 0
        and all(
            sample.get("keyword_visible") is True
            and sample.get("autocomplete_visible") is True
            for sample in samples
        )
        and bool(visibility)
        and len(visibility) == len(samples)
        and not warmup_failures
        and percentile(visibility, .99) <= p99_limit_seconds
    )


def _instrument(service: DocumentSubmissionService, state: DynamicStateStore,
                publisher: GenerationPublisher, sample: dict) -> Callable[[], None]:
    """Record actual calls made inside submit(), summed once per stage/submission."""
    restorers: list[Callable[[], None]] = []

    def wrap(owner, name: str, stage: str) -> None:
        original = getattr(owner, name)

        def measured(*args, **kwargs):
            started = time.perf_counter()
            try:
                return original(*args, **kwargs)
            finally:
                sample[stage] = sample.get(stage, 0.0) + time.perf_counter() - started

        setattr(owner, name, measured)
        restorers.append(lambda: setattr(owner, name, original))

    # These are the very functions invoked by DocumentSubmissionService.submit.
    wrap(submission_service_module, "validate_submission", "validation_and_preparation")
    wrap(submission_service_module, "prepare_submission_content", "validation_and_preparation")
    wrap(state, "claim_submission", "submission_claim_and_document_id_reservation")
    wrap(state, "reserve_term_ids", "term_id_reservation")
    wrap(service.builder, "build", "delta_generation")
    wrap(publisher, "publish", "artifact_validation_and_publication")
    wrap(publisher, "resume_unpublished", "artifact_validation_and_publication")

    def restore() -> None:
        for restore_one in reversed(restorers):
            restore_one()
    return restore


def _initialize_fixture(root: Path) -> None:
    if root.exists() and (not root.is_dir() or any(root.iterdir())):
        raise ValueError("--root must be an empty disposable directory; refusing to modify existing data")
    root.mkdir(parents=True, exist_ok=True)
    documents = [document_to_dict(preprocess_submission(validate_submission({
        "title": f"Fixture document {index}",
        "body": f"Deterministic base fixture document number {index} for dynamic submission benchmark.",
    }), doc_id=index)) for index in range(1, 21)]
    document_path = root / "data" / "processed" / "documents.jsonl"
    document_path.parent.mkdir(parents=True, exist_ok=True)
    document_path.write_text("".join(json.dumps(row) + "\n" for row in documents), encoding="utf-8")
    Lexicon.build(documents).save(root)


class _EmptyBasePostingStorage:
    """The measured query terms are new; the disposable base has no such terms."""

    def load_barrels_for_terms(self, _term_ids, _metadata):
        return {0: []}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True,
                        help="empty disposable directory for the fixture; existing data is refused")
    parser.add_argument("--count", type=int, default=1000,
                        help="measured submissions to attempt (acceptance requires 1000 successes)")
    parser.add_argument("--body-bytes", type=int, default=256)
    parser.add_argument("--warmup", type=int, default=5)
    parser.add_argument("--repetitions", type=int, default=30,
                        help="warmed request and full-corpus insertion repetitions (minimum 30)")
    parser.add_argument("--concurrency", type=int, default=6,
                        help="simultaneous search/autocomplete request pairs")
    parser.add_argument("--corpus-root", type=Path, default=ROOT,
                        help="source root for the disposable full-corpus insertion run")
    args = parser.parse_args(argv)
    if args.count < 1 or args.body_bytes < 1 or args.warmup < 0 or args.repetitions < 30 or args.concurrency < 1:
        parser.error("count/body-bytes/concurrency must be positive, warmup non-negative, repetitions at least 30")

    root = args.root.expanduser().resolve()
    try:
        configured_root = Path(os.environ.get("CODEATLAS_ROOT", ROOT)).expanduser().resolve()
        if root == configured_root or configured_root in root.parents or root in configured_root.parents:
            raise ValueError("benchmark fixture must be separate from the configured CodeAtlas root")
        _initialize_fixture(root)
    except Exception as error:
        parser.error(str(error))

    state = DynamicStateStore(root)
    publisher = GenerationPublisher(state)
    service = DocumentSubmissionService(state, publisher)
    query_processor = QueryProcessor()
    autocomplete = GenerationAwareAutocompleteService(publisher, normalizer=query_processor.normalize)
    base_lexicon = Lexicon.load(root)
    search_service = SearchService(
        query_processor=query_processor,
        lexicon_lookup=LexiconLookup(),
        candidate_retriever=CandidateRetriever(),
        ranker=Ranker(),
        result_hydrator=ResultHydrator(),
        lexicon=base_lexicon,
        barrel_storage=_EmptyBasePostingStorage(),
        barrel_metadata=BarrelMetadata(1024),
        document_store=DocumentStore(root / "data" / "processed" / "documents.jsonl"),
        total_documents=20,
        generation_publisher=publisher,
    )
    body = "benchmark corpus token " + ("x " * max(1, (args.body_bytes - 24) // 2))

    # Capture a true first request against a fresh runtime before any warmup or
    # measured requests populate its generation and autocomplete caches.
    cold_term = unique_searchable_term(1_500_000)
    cold_outcome = service.submit({"title": f"{cold_term} cold-start probe", "body": f"{cold_term} {body}"})
    cold_search_started = time.perf_counter()
    cold_results = search_service.search(cold_term, limit=10)
    cold_search_seconds = time.perf_counter() - cold_search_started
    cold_auto_started = time.perf_counter()
    cold_suggestions = autocomplete.suggest(cold_term, limit=10)
    cold_auto_seconds = time.perf_counter() - cold_auto_started
    cold_start = {
        "search_ms": round(cold_search_seconds * 1000, 3),
        "autocomplete_ms": round(cold_auto_seconds * 1000, 3),
        "valid_results": any(result.doc_id == cold_outcome.body["doc_id"] for result in cold_results)
        and cold_term in cold_suggestions,
    }
    if not cold_start["valid_results"]:
        raise RuntimeError("cold-start read-after-write probes failed")

    warmup_failures = []
    for index in range(args.warmup):
        token = unique_searchable_term(1_000_000 + index)
        try:
            outcome = service.submit({"title": f"{token} warmup title", "body": f"{token} {body}"})
            if outcome.status_code not in (200, 201):
                raise RuntimeError(f"unexpected submission status {outcome.status_code}")
        except Exception as error:
            warmup_failures.append({"run": index + 1, "error": f"{type(error).__name__}: {error}"})

    samples = []
    run_started = time.perf_counter()
    for index in range(args.count):
        expected_term = unique_searchable_term(index)
        payload = {"title": f"{expected_term} unique benchmark title", "body": f"{expected_term} {body}"}
        sample = {"number": index + 1, "submission_latency": None,
                  "end_to_end_visibility_latency": None, "status": "failed", "error": None}
        restore = _instrument(service, state, publisher, sample)
        try:
            def keyword_probe(outcome):
                results = search_service.search(expected_term, limit=10)
                return any(result.doc_id == outcome.body["doc_id"] for result in results)

            outcome = measure_submission_visibility(
                sample,
                lambda: service.submit(payload),
                keyword_probe,
                lambda _outcome: autocomplete.suggest(expected_term, limit=10),
                expected_term,
            )
            if outcome.status_code not in (200, 201):
                raise RuntimeError(f"unexpected submission status {outcome.status_code}")
            sample["status"] = "success"
        except Exception as error:
            sample["error"] = f"{type(error).__name__}: {error}"
        finally:
            restore()
        samples.append(sample)
    elapsed = time.perf_counter() - run_started

    # Repeated warmed read requests, then a concurrent batch against the same
    # stable generation. Every request validates the expected inserted result.
    request_term = unique_searchable_term(args.count - 1)

    def timed_request_pair():
        started = time.perf_counter()
        results = search_service.search(request_term, limit=10)
        suggestions = autocomplete.suggest(request_term, limit=10)
        duration = time.perf_counter() - started
        valid = bool(results) and request_term in suggestions
        return duration, valid

    warmed_pairs = [timed_request_pair() for _ in range(args.repetitions)]
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.concurrency) as executor:
        concurrent_pairs = list(executor.map(lambda _index: timed_request_pair(),
                                             range(args.repetitions * args.concurrency)))
    if not all(valid for _duration, valid in warmed_pairs + concurrent_pairs):
        raise RuntimeError("warmed or concurrent request returned invalid results")

    corpus_source = args.corpus_root.expanduser().resolve()
    corpus_destination = root / "full-corpus-insertions"
    full_corpus = benchmark_full_corpus_insertions(
        corpus_source, corpus_destination, repetitions=args.repetitions, body=body
    )

    successful = sum(sample["status"] == "success" for sample in samples)
    failed = len(samples) - successful
    submission_latency = summarize_submission_samples(samples, "submission_latency")
    visibility_latency = summarize_submission_samples(samples, "end_to_end_visibility_latency")
    target_passed = acceptance_passed(samples, warmup_failures=warmup_failures)
    result = {
        "fixture_root": str(root),
        "fixture": "deterministic 20-document base corpus; generated submissions retained under this disposable root",
        "invocation": f"python scripts/benchmark_dynamic_submissions.py --root {root} --count {args.count} --warmup {args.warmup} --body-bytes {args.body_bytes} --repetitions {args.repetitions} --concurrency {args.concurrency} --corpus-root {corpus_source}",
        "concurrency": 1,
        "warmup": {"runs": args.warmup, "run_numbers": list(range(1, args.warmup + 1)),
                    "excluded_from_samples": True, "failures": warmup_failures},
        "sample_count": len(samples),
        "successful_submissions": successful,
        "failed_submissions": failed,
        "throughput_successful_submissions_per_second": round(successful / elapsed, 3) if elapsed else 0.0,
        "submission_latency": submission_latency,
        "end_to_end_visibility_latency": visibility_latency,
        "stage_timings": {stage: summarize_submission_samples(samples, stage) for stage in STAGES},
        "read_after_write": {
            "keyword_visibility": summarize_submission_samples(samples, "keyword_visibility"),
            "autocomplete_visibility": summarize_submission_samples(samples, "autocomplete_visibility"),
        },
        "hardware": machine_specifications(),
        "corpus": {"fixture_documents": 20, "full_corpus_source": str(corpus_source),
                   "full_corpus_document_count": full_corpus["base_document_count"]},
        "cold_start_requests": cold_start,
        "warmed_requests": summarize_latencies_ms([duration for duration, _valid in warmed_pairs]),
        "concurrent_requests": {
            "workers": args.concurrency,
            "request_pairs": len(concurrent_pairs),
            "latency": summarize_latencies_ms([duration for duration, _valid in concurrent_pairs]),
            "all_results_valid": all(valid for _duration, valid in concurrent_pairs),
        },
        "full_corpus_insertions": full_corpus,
        "python": sys.version,
        "sqlite": sqlite3.sqlite_version,
        "body_bytes_requested": args.body_bytes,
        "acceptance_target": {
            "required_successful_submissions": 1000,
            "p99_limit_ms": 60_000,
            "percentiles": visibility_latency,
            "passed": target_passed,
        },
        "failures": [sample for sample in samples if sample["status"] == "failed"],
        "timing_boundary": "submission_latency is service.submit() only; end_to_end_visibility_latency starts immediately before submit and ends only after actual keyword search finds the new doc_id and autocomplete returns its exact unique term",
        "percentile_method": "nearest rank: sorted[ceil(q*n)-1]; each metric reports its own measured submission sample_count",
    }
    print(json.dumps(result, indent=2))
    return 0 if failed == 0 and not warmup_failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
