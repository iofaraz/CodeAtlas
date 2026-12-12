"""End-to-end keyword search over base and published delta generations."""

import json
import math
import multiprocessing
import threading
from collections import Counter
from pathlib import Path

import pytest

from backend.search_engine.dynamic_state import DynamicStateStore
from backend.search_engine.indexing.barrels import BarrelMetadata
from backend.search_engine.indexing.delta_index import DeltaGenerationSnapshot, DeltaIndexBuilder
from backend.search_engine.indexing.generation_publication import GenerationPublisher
from backend.search_engine.indexing.lexicon import Lexicon
from backend.search_engine.preprocessing.pipeline import document_to_dict
from backend.search_engine.preprocessing.submission import (
    prepare_submission_content,
    preprocess_submission,
    validate_submission,
)
from backend.search_engine.query import LexiconLookup, QueryProcessor
from backend.search_engine.search import CandidateRetriever, DocumentStore, Ranker, ResultHydrator, SearchService


class BasePostingStorage:
    def __init__(self, records):
        self.records = records

    def load_barrels_for_terms(self, term_ids, _metadata):
        wanted = set(term_ids)
        return {0: [record for record in self.records if record["term_id"] in wanted]}


class BlockingQueryProcessor:
    def __init__(self, entered, resume):
        self.entered = entered
        self.resume = resume

    def process(self, query):
        self.entered.set()
        assert self.resume.wait(30)
        return QueryProcessor().process(query)


def _processed(title, body, tags, doc_id):
    return document_to_dict(
        preprocess_submission(
            validate_submission({"title": title, "body": body, "tags": tags}),
            doc_id=doc_id,
        )
    )


def _base_root(root):
    docs = [
        _processed("shared apple", "baseonly body", ["python"], 1),
        _processed("apple beta", "common body", ["python"], 2),
    ]
    path = root / "data" / "processed" / "documents.jsonl"
    path.parent.mkdir(parents=True)
    path.write_text("".join(json.dumps(doc) + "\n" for doc in docs), encoding="utf-8")
    lexicon = Lexicon.build(docs)
    lexicon.save(root)
    return docs, lexicon


def _base_postings(docs, lexicon):
    postings = {}
    for doc in docs:
        term_counts = {}
        for field, tokens in (
            ("title_tf", doc["title_tokens"]),
            ("body_tf", doc["body_tokens"]),
            ("tag_tf", doc["tag_tokens"]),
        ):
            term_counts[field] = Counter(tokens)
        for term in set().union(*(set(counts) for counts in term_counts.values())):
            term_id = lexicon.get_term_id(term)
            posting = postings.setdefault(term_id, {})
            posting[doc["doc_id"]] = {
                "doc_id": doc["doc_id"],
                "title_tf": term_counts["title_tf"][term],
                "body_tf": term_counts["body_tf"][term],
                "tag_tf": term_counts["tag_tf"][term],
            }
    return [
        {"term_id": term_id, "df": len(rows), "postings": [rows[k] for k in sorted(rows)]}
        for term_id, rows in sorted(postings.items())
    ]


def _service(root, lexicon, base_docs, publisher, *, query_processor=None):
    return SearchService(
        query_processor=query_processor or QueryProcessor(),
        lexicon_lookup=LexiconLookup(),
        candidate_retriever=CandidateRetriever(),
        ranker=Ranker(),
        result_hydrator=ResultHydrator(),
        lexicon=lexicon,
        barrel_storage=BasePostingStorage(_base_postings(base_docs, lexicon)),
        barrel_metadata=BarrelMetadata(10),
        document_store=DocumentStore(root / "data" / "processed" / "documents.jsonl"),
        total_documents=len(base_docs),
        generation_publisher=publisher,
    )


def _stage(root, store, title, body, generation_id, parent):
    submission = validate_submission({"title": title, "body": body, "tags": ["python"]})
    claim = store.claim_submission(prepare_submission_content(submission))
    document = _processed(title, body, ["python"], claim.document_id)
    terms = set(document["title_tokens"] + document["body_tokens"] + document["tag_tokens"])
    reservations = store.reserve_term_ids(terms)
    staged = DeltaIndexBuilder().build(
        [document], reserved_term_ids=reservations, parent_generation=parent,
        generation_id=generation_id,
        output_staging_directory=root / "state" / "staging" / generation_id,
    )
    return claim, staged, document


def _publish_staged(root, staging, generation_id, operation_id, output):
    store = DynamicStateStore(root)
    publisher = GenerationPublisher(store)
    parent = publisher.load_active()
    snapshot = DeltaGenerationSnapshot.load(
        root, staging, generation_id=generation_id, parent_generation=parent
    )
    try:
        publisher.publish(
            snapshot, operation_id=operation_id,
            expected_parent_generation_id=parent.generation_id,
        )
        output.put(None)
    except Exception as error:  # pragma: no cover - assertion reports child exception
        output.put(repr(error))
        raise


def _make_published_service(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    base_docs, lexicon = _base_root(root)
    store = DynamicStateStore(root)
    publisher = GenerationPublisher(store)
    parent = DeltaGenerationSnapshot.from_base(root)
    claim, staged, dynamic_doc = _stage(
        root, store, "shared deltaonly", "freshword", "g1", parent
    )
    publisher.publish(staged, operation_id=claim.operation_id, expected_parent_generation_id="base")
    return root, base_docs, lexicon, store, publisher, claim, dynamic_doc, _service(
        root, lexicon, base_docs, publisher
    )


def test_base_dynamic_shared_terms_statistics_ranking_and_hydration(tmp_path):
    root, _base, _lexicon, store, _publisher, claim, dynamic_doc, service = _make_published_service(tmp_path)

    base_results = service.search("baseonly")
    dynamic_results = service.search("deltaonly")
    shared_results = service.search("shared")

    assert [(r.doc_id, r.title) for r in base_results] == [(1, "shared apple")]
    assert [(r.doc_id, r.title) for r in dynamic_results] == [(claim.document_id, "shared deltaonly")]
    assert [(r.doc_id, r.title) for r in shared_results] == [(1, "shared apple"), (claim.document_id, "shared deltaonly")]
    expected = 3.0 * (math.log((3 + 1) / (2 + 1)) + 1)
    assert all(result.score == pytest.approx(expected) for result in shared_results)
    assert shared_results[-1].body == dynamic_doc["body"]
    assert shared_results[-1].tags == ["python"]
    assert service.generation_publisher.active_generation_id() == "g1"
    duplicate = store.claim_submission(
        prepare_submission_content(
            validate_submission({
                "title": "shared deltaonly", "body": "freshword", "tags": ["python"]
            })
        )
    )
    assert duplicate.duplicate is True
    assert duplicate.document_id == claim.document_id
    assert service.generation_publisher.load_active().document_store.document_count == 3


def test_delta_candidates_merge_shared_terms_and_deduplicate_base_postings(tmp_path):
    _root, base_docs, lexicon, _store, publisher, _claim, _doc, service = _make_published_service(tmp_path)
    with publisher.capture_snapshot() as snapshot:
        term_id = snapshot.combined_lexicon.get_term_id("shared")
        assert term_id is not None
        query_terms = [service.lexicon_lookup.resolve(QueryProcessor().process("shared"), snapshot.combined_lexicon)[0]]
        duplicate_record = next(
            record for record in service.barrel_storage.records
            if record["term_id"] == term_id
        )
        service.barrel_storage.records.append(duplicate_record)
        candidates = service.candidate_retriever.retrieve(
            query_terms, service.barrel_storage, service.barrel_metadata, snapshot=snapshot
        )
        assert [candidate.doc_id for candidate in candidates] == [1, 3]
        assert snapshot.combined_lexicon.get_document_frequency(term_id) == 2
        assert snapshot.document_store.document_count == 3


def test_unpublished_generation_documents_and_terms_are_invisible(tmp_path):
    root, base_docs, lexicon, store, publisher, _claim, _doc, service = _make_published_service(tmp_path)
    parent = publisher.load_active()
    claim, _staged, _document = _stage(root, store, "stagedonly", "hidden body", "g2", parent)

    assert service.search("stagedonly") == []
    assert store.get_operation(claim.operation_id).state == "pending"
    assert publisher.active_generation_id() == "g1"


def test_reader_lease_is_released_after_success_and_search_exception(tmp_path):
    _root, _docs, _lexicon, store, publisher, _claim, _doc, service = _make_published_service(tmp_path)
    assert service.search("deltaonly")
    connection = store._connect()
    assert connection.execute("SELECT COUNT(*) FROM generation_reader_leases").fetchone()[0] == 0
    connection.close()

    service.query_processor = type("FailingProcessor", (), {"process": lambda *_: (_ for _ in ()).throw(RuntimeError("injected"))})()
    with pytest.raises(RuntimeError, match="injected"):
        service.search("deltaonly")
    connection = store._connect()
    assert connection.execute("SELECT COUNT(*) FROM generation_reader_leases").fetchone()[0] == 0
    connection.close()


def test_search_uses_captured_generation_while_another_process_publishes(tmp_path):
    root, base_docs, lexicon, store, publisher, _claim1, _doc1, _service1 = _make_published_service(tmp_path)
    parent = publisher.load_active()
    claim2, staged2, _doc2 = _stage(root, store, "processonly", "process body", "g2", parent)
    entered, resume = threading.Event(), threading.Event()
    service = _service(
        root, lexicon, base_docs, publisher,
        query_processor=BlockingQueryProcessor(entered, resume),
    )
    results = []
    error = []

    def run_search():
        try:
            results.extend(service.search("processonly"))
        except Exception as exc:  # pragma: no cover - surfaced below
            error.append(exc)

    search_thread = threading.Thread(target=run_search)
    search_thread.start()
    assert entered.wait(10)
    context = multiprocessing.get_context("spawn")
    output = context.Queue()
    process = context.Process(
        target=_publish_staged,
        args=(str(root), str(staged2.generation_directory), "g2", claim2.operation_id, output),
    )
    process.start()
    process.join(30)
    assert process.exitcode == 0
    assert output.get(timeout=5) is None
    resume.set()
    search_thread.join(30)

    assert not error
    assert results == []  # the captured g1 view does not contain processonly
    assert [(result.doc_id, result.title) for result in service.search("processonly")] == [
        (claim2.document_id, "processonly")
    ]


def test_cleanup_keeps_generation_used_by_active_search(tmp_path):
    root, _base, _lexicon, store, publisher, _claim1, _doc1, _service1 = _make_published_service(tmp_path)
    with publisher.capture_snapshot() as captured:
        parent = captured
        claim2, staged2, _doc2 = _stage(root, store, "nextterm", "second body", "g2", parent)
        publisher.publish(staged2, operation_id=claim2.operation_id, expected_parent_generation_id="g1")
        assert publisher.cleanup_retired(retain_seconds=0) == ()
        assert (publisher.generations_directory / "g1").is_dir()
        assert captured.generation_id == "g1"

