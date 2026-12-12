"""Dynamic semantic coverage, hybrid provenance, and refresh validation."""

import json
import multiprocessing
import threading
from contextlib import contextmanager
from types import SimpleNamespace

import numpy as np
import pytest

from backend.search_engine.dynamic_state import DynamicStateStore
from backend.search_engine.indexing.delta_index import DeltaGenerationSnapshot, DeltaIndexBuilder
from backend.search_engine.indexing.generation_publication import GenerationPublisher
from backend.search_engine.indexing.lexicon import Lexicon
from backend.search_engine.preprocessing.pipeline import document_to_dict
from backend.search_engine.preprocessing.submission import (
    prepare_submission_content,
    preprocess_submission,
    validate_submission,
)
from backend.search_engine.query import QueryProcessor
from backend.search_engine.search.models import SearchResult
from backend.search_engine.semantic.coverage import SemanticCoverage
from backend.search_engine.semantic.document_embeddings import TEXT_PREPARATION
from backend.search_engine.semantic.document_store import JsonlDocumentStore
from backend.search_engine.semantic.embedding_storage import EmbeddingIndex, EmbeddingStorageError, load_embeddings
from backend.search_engine.semantic.embedding_model import ModelUnavailableError
from backend.search_engine.semantic.hybrid_search import HybridSearchService
from backend.search_engine.semantic.models import SemanticSearchResult
from backend.search_engine.semantic.refresh import build_lsa_refresh
from backend.search_engine.semantic.lsa_model import LsaModel
from backend.search_engine.semantic.semantic_retriever import SemanticRetriever


class VectorModel:
    name = "test/lsa"
    version = "test-v1"
    dimension = 2

    def embed_query(self, _text):
        return np.asarray([1.0, 0.0], dtype=np.float32)

    def embed_documents(self, texts):
        return np.tile(self.embed_query(""), (len(texts), 1))


def _document(title, body, doc_id):
    return document_to_dict(
        preprocess_submission(validate_submission({"title": title, "body": body}), doc_id=doc_id)
    )


def _root(path, count=2):
    path.mkdir(parents=True)
    docs = [_document(f"alpha shared{n}", f"common body term{n}", n + 1) for n in range(count)]
    document_path = path / "data" / "processed" / "documents.jsonl"
    document_path.parent.mkdir(parents=True)
    document_path.write_text("".join(json.dumps(doc) + "\n" for doc in docs), encoding="utf-8")
    Lexicon.build(docs).save(path)
    return docs, document_path


def _publish_one_dynamic(root, store, publisher, parent, title="alpha dynamic"):
    submission = validate_submission({"title": title, "body": "dynamic unique body"})
    claim = store.claim_submission(prepare_submission_content(submission))
    document = document_to_dict(preprocess_submission(submission, doc_id=claim.document_id))
    terms = set(document["title_tokens"] + document["body_tokens"] + document["tag_tokens"])
    reserved = store.reserve_term_ids(terms)
    staged = DeltaIndexBuilder().build(
        [document], reserved_term_ids=reserved, parent_generation=parent,
        generation_id=f"g{claim.document_id}",
        output_staging_directory=root / "state" / "staging" / f"g{claim.document_id}",
    )
    active = publisher.publish(
        staged, operation_id=claim.operation_id,
        expected_parent_generation_id=parent.generation_id,
    )
    return claim, active


def _stage_dynamic(root, store, parent, title, generation_id):
    submission = validate_submission({"title": title, "body": "dynamic unique body"})
    claim = store.claim_submission(prepare_submission_content(submission))
    document = document_to_dict(preprocess_submission(submission, doc_id=claim.document_id))
    terms = set(document["title_tokens"] + document["body_tokens"] + document["tag_tokens"])
    staged = DeltaIndexBuilder().build(
        [document], reserved_term_ids=store.reserve_term_ids(terms),
        parent_generation=parent, generation_id=generation_id,
        output_staging_directory=root / "state" / "staging" / generation_id,
    )
    return claim, staged


def _publish_child(root, staging, generation_id, operation_id, output):
    publisher = GenerationPublisher(DynamicStateStore(root))
    parent = publisher.load_active()
    staged = DeltaGenerationSnapshot.load(
        root, staging, generation_id=generation_id, parent_generation=parent
    )
    publisher.publish(
        staged, operation_id=operation_id,
        expected_parent_generation_id=parent.generation_id,
    )
    output.put("published")


def _semantic_retriever(document_path, model=None, doc_ids=(2, 3)):
    model = model or VectorModel()
    matrix = np.asarray([[1.0, 0.0] for _ in doc_ids], dtype=np.float32)
    metadata = {
        "model_name": model.name,
        "model_version": model.version,
        "dimension": model.dimension,
        "text_preparation": TEXT_PREPARATION,
        "corpus_generation_id": "base",
    }
    index = EmbeddingIndex(np.asarray(doc_ids, dtype=np.int64), matrix, metadata)
    return SemanticRetriever(index, model, QueryProcessor(), JsonlDocumentStore(document_path))


def test_base_semantic_coverage_and_dynamic_documents_are_pending(tmp_path):
    root = tmp_path / "root"
    _base, document_path = _root(root)
    state = DynamicStateStore(root)
    publisher = GenerationPublisher(state)
    claim, snapshot = _publish_one_dynamic(
        root, state, publisher, DeltaGenerationSnapshot.from_base(root)
    )
    retriever = _semantic_retriever(document_path, doc_ids=(1,))

    coverage = retriever.coverage_for(snapshot)
    assert coverage.embedding_generation_id == "base"
    assert coverage.active_generation_id == snapshot.generation_id
    assert coverage.covered_doc_ids == frozenset({1})
    assert coverage.pending_doc_ids == frozenset({2, claim.document_id})
    results = retriever.search_with_snapshot("alpha", 10, snapshot)
    assert [result.doc_id for result in results] == [1]
    assert all(result.source == "semantic" for result in results)


def test_semantic_coverage_rejects_model_version_mismatch(tmp_path):
    _docs, path = _root(tmp_path / "root")
    model = VectorModel()
    index = EmbeddingIndex(
        np.asarray([2]), np.asarray([[1.0, 0.0]], dtype=np.float32),
        {"model_name": model.name, "model_version": "wrong", "dimension": 2,
         "text_preparation": TEXT_PREPARATION},
    )
    with pytest.raises(EmbeddingStorageError, match="built with"):
        SemanticRetriever(index, model, QueryProcessor(), JsonlDocumentStore(path))


def test_semantic_vectors_from_unrelated_generation_are_not_covered(tmp_path):
    root = tmp_path / "root"
    _docs, path = _root(root)
    snapshot = DeltaGenerationSnapshot.from_base(root)
    retriever = _semantic_retriever(path, doc_ids=(1,))
    retriever.embedding_generation_id = "unrelated-generation"

    coverage = retriever.coverage_for(snapshot)

    assert coverage.covered_doc_ids == frozenset()
    assert coverage.pending_doc_ids == frozenset({1, 2})
    assert retriever.search_with_snapshot("alpha", snapshot=snapshot) == []


class FixedKeyword:
    def __init__(self, snapshot, results):
        self.snapshot, self.results, self.received_snapshot = snapshot, results, None

    @contextmanager
    def capture_generation_snapshot(self):
        yield self.snapshot

    def search_with_snapshot(self, query, limit, snapshot):
        self.received_snapshot = snapshot
        return self.results[:limit]

    def search(self, query, limit=10):
        return self.results[:limit]


class FixedSemantic:
    def __init__(self, result, coverage):
        self.result, self.coverage, self.received_snapshot = result, coverage, None

    def search_with_snapshot(self, query, limit=10, snapshot=None):
        self.received_snapshot = snapshot
        return [self.result][:limit]

    def coverage_for(self, snapshot):
        assert snapshot is self.received_snapshot
        return self.coverage

    def search(self, query, limit=10):
        return [self.result][:limit]


class PausingSemantic(FixedSemantic):
    def __init__(self, result, coverage, entered, resume):
        super().__init__(result, coverage)
        self.entered, self.resume = entered, resume

    def search_with_snapshot(self, query, limit=10, snapshot=None):
        self.received_snapshot = snapshot
        self.entered.set()
        assert self.resume.wait(30)
        return [self.result][:limit]


class PublisherKeyword(FixedKeyword):
    def __init__(self, publisher, dynamic_doc_id):
        self.publisher = publisher
        self.dynamic_doc_id = dynamic_doc_id
        self.received_snapshot = None

    @contextmanager
    def capture_generation_snapshot(self):
        with self.publisher.capture_snapshot() as snapshot:
            yield snapshot

    def search_with_snapshot(self, query, limit, snapshot):
        self.received_snapshot = snapshot
        if snapshot.generation_id == "g2":
            return [SearchResult(self.dynamic_doc_id, 3.0, "dynamic", "body", [])]
        return []

    def search(self, query, limit=10):
        raise AssertionError("hybrid service must use the captured snapshot")


def test_hybrid_marks_uncovered_keyword_results_without_semantic_score():
    snapshot = object()
    keyword = FixedKeyword(snapshot, [SearchResult(2, 5.0, "dynamic", "body", [])])
    semantic = FixedSemantic(
        SemanticSearchResult(1, 0.9, "covered", "body", [], "semantic"),
        SimpleNamespace(
            covered_doc_ids=frozenset({1}),
            as_dict=lambda: {"status": "pending_refresh", "covered_document_count": 1},
        ),
    )
    outcome = HybridSearchService(keyword, semantic, rrf_k=0).search_with_metadata(
        "q", 5, "hybrid"
    )
    by_id = {result.doc_id: result for result in outcome.results}
    assert by_id[1].source == "hybrid"
    assert by_id[2].source == "keyword_only"
    assert by_id[2].score == pytest.approx(1.0)
    assert keyword.received_snapshot is semantic.received_snapshot is snapshot
    assert outcome.semantic_coverage["status"] == "pending_refresh"


def test_hybrid_keeps_one_real_generation_lease_during_process_publication(tmp_path):
    root = tmp_path / "root"
    _root(root)
    store = DynamicStateStore(root)
    publisher = GenerationPublisher(store)
    first, snapshot = _publish_one_dynamic(
        root, store, publisher, DeltaGenerationSnapshot.from_base(root)
    )
    claim2, staged2 = _stage_dynamic(root, store, snapshot, "processnew", "g2")
    entered, resume = threading.Event(), threading.Event()
    coverage = SimpleNamespace(
        as_dict=lambda: {"status": "pending_refresh", "covered_document_count": 1}
    )
    semantic = PausingSemantic(
        SemanticSearchResult(1, 0.9, "covered", "body", [], "semantic"),
        coverage, entered, resume,
    )
    keyword = PublisherKeyword(publisher, claim2.document_id)
    hybrid = HybridSearchService(keyword, semantic)
    results, errors = [], []

    def run():
        try:
            results.extend(hybrid.search("q", 10, "hybrid"))
        except Exception as error:  # pragma: no cover - surfaced below
            errors.append(error)

    request = threading.Thread(target=run)
    request.start()
    assert entered.wait(10)
    captured = semantic.received_snapshot
    context = multiprocessing.get_context("spawn")
    output = context.Queue()
    process = context.Process(
        target=_publish_child,
        args=(str(root), str(staged2.generation_directory), "g2", claim2.operation_id, output),
    )
    process.start()
    process.join(30)
    assert process.exitcode == 0
    assert output.get(timeout=5) == "published"
    resume.set()
    request.join(30)

    assert not errors and not request.is_alive()
    assert keyword.received_snapshot is captured
    assert captured.generation_id == snapshot.generation_id
    assert all(result.doc_id != claim2.document_id for result in results)
    assert publisher.active_generation_id() == "g2"
    connection = store._connect()
    assert connection.execute("SELECT COUNT(*) FROM generation_reader_leases").fetchone()[0] == 0
    connection.close()
    assert first.document_id in captured.document_store.doc_ids()


def test_semantic_exception_releases_generation_reader_lease(tmp_path):
    root = tmp_path / "root"
    _root(root)
    store = DynamicStateStore(root)
    publisher = GenerationPublisher(store)
    keyword = PublisherKeyword(publisher, 999)

    class BrokenSemantic:
        def search_with_snapshot(self, query, limit=10, snapshot=None):
            raise RuntimeError("semantic failure")

    with pytest.raises(RuntimeError, match="semantic failure"):
        HybridSearchService(keyword, BrokenSemantic()).search("q", mode="semantic")
    connection = store._connect()
    assert connection.execute("SELECT COUNT(*) FROM generation_reader_leases").fetchone()[0] == 0
    connection.close()


def test_safe_lsa_refresh_build_validates_coverage_and_stays_unpublished(tmp_path):
    root = tmp_path / "root"
    _docs, _path = _root(root, count=4)
    publisher = GenerationPublisher(DynamicStateStore(root))
    output = root / "state" / "semantic-refresh" / "test-build"

    manifest = build_lsa_refresh(
        publisher, output, dimension=1, min_df=1, max_terms=100
    )

    assert manifest["publication_status"] == "pending"
    assert manifest["corpus_generation_id"] == "base"
    assert (output / "semantic" / "semantic_coverage.json").is_file()
    assert (output / "semantic" / "lsa_model.npz").is_file()
    assert publisher.active_generation_id() == "base"
    coverage_path = output / "semantic" / "semantic_coverage.json"
    coverage = json.loads(coverage_path.read_text(encoding="utf-8"))
    assert coverage["embedding_document_ids"] == [1, 2, 3, 4]

    with pytest.raises(EmbeddingStorageError, match="not found"):
        load_embeddings(output / "missing-semantic")
    model_path = output / "semantic" / "lsa_model.npz"
    model_path.write_bytes(b"corrupt model")
    with pytest.raises(ModelUnavailableError):
        LsaModel.load(output / "semantic")

    embeddings = output / "semantic" / "document_embeddings.jsonl"
    embeddings.write_text("corrupt\n", encoding="utf-8")
    with pytest.raises(EmbeddingStorageError, match="checksum|invalid record"):
        load_embeddings(output / "semantic")


def test_failed_lsa_refresh_cleans_staging_and_does_not_publish(tmp_path):
    root = tmp_path / "root"
    _root(root, count=2)
    publisher = GenerationPublisher(DynamicStateStore(root))
    output = root / "state" / "semantic-refresh" / "failed"
    with pytest.raises(ValueError, match="LSA needs"):
        build_lsa_refresh(publisher, output, dimension=1, min_df=100)
    assert not output.exists()
    assert not list(output.parent.glob(".failed.building-*"))
    assert publisher.active_generation_id() == "base"

