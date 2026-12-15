"""Atomic semantic reference publication, recovery, and model selection tests."""
import json
import os
from pathlib import Path
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from search_engine.dynamic_state import DynamicStateStore
from search_engine.indexing.delta_index import DeltaIndexBuilder, DeltaGenerationSnapshot
from search_engine.indexing.generation_publication import (
    GenerationPublisher,
    PublicationError,
    StaleSemanticSourceError,
)
from search_engine.indexing.lexicon import Lexicon
from search_engine.preprocessing.pipeline import document_to_dict
from search_engine.preprocessing.submission import (
    prepare_submission_content,
    preprocess_submission,
    validate_submission,
)
from search_engine.query import QueryProcessor
from search_engine.semantic.document_store import JsonlDocumentStore
from search_engine.semantic.document_embeddings import build_document_embeddings
from search_engine.semantic.lsa_model import LsaModel
from search_engine.semantic.refresh import build_lsa_refresh
from search_engine.semantic.retriever_provider import SemanticRetrieverProvider


def _document(doc_id, title, body):
    return document_to_dict(
        preprocess_submission(validate_submission({"title": title, "body": body}), doc_id=doc_id)
    )


def _root(path):
    path.mkdir(parents=True)
    docs = [
        _document(2, "car engine repair", "car engine system"),
        _document(5, "car automobile engine", "engine oil system"),
        _document(8, "banana bread recipe", "bread flour cake"),
        _document(9, "banana flour cake", "bread recipe flour"),
    ]
    file = path / "data" / "processed" / "documents.jsonl"
    file.parent.mkdir(parents=True)
    file.write_text("".join(json.dumps(doc) + "\n" for doc in docs), encoding="utf-8")
    Lexicon.build(docs).save(path)
    return file


def _build(root, publisher, *, dimension=2):
    target = root / "state" / "semantic-refresh" / f"build-{dimension}"
    return build_lsa_refresh(publisher, target, dimension=dimension, min_df=1), target


def _provider_service(root, publisher, documents_path):
    @contextmanager
    def capture():
        with publisher.capture_snapshot() as snapshot:
            yield snapshot

    return SimpleNamespace(
        generation_publisher=publisher,
        query_processor=QueryProcessor(),
        document_store=JsonlDocumentStore(documents_path),
        capture_generation_snapshot=capture,
    )


def test_semantic_publication_is_atomic_and_snapshot_selects_exact_artifacts(tmp_path):
    root = tmp_path / "root"
    documents_path = _root(root)
    publisher = GenerationPublisher(DynamicStateStore(root))
    manifest, staging = _build(root, publisher)

    reference = publisher.publish_semantic_refresh(staging)

    assert reference.source_generation_id == "base"
    assert reference.publication_status == "published"
    assert publisher.validate_active_semantic_reference() == reference
    with publisher.capture_snapshot() as snapshot:
        assert snapshot.semantic_reference == reference
        provider = SemanticRetrieverProvider(_provider_service(root, publisher, documents_path))
        retriever = provider._load(snapshot)
        assert (retriever._model.name, retriever._model.version) == (
            reference.model_name, reference.model_version
        )
        assert retriever.embedding_generation_id == manifest["corpus_generation_id"]


def test_failed_validation_never_publishes_a_reference(tmp_path):
    root = tmp_path / "root"
    _root(root)
    publisher = GenerationPublisher(DynamicStateStore(root))
    _manifest, staging = _build(root, publisher)
    artifact = staging / "semantic" / "lsa_model.npz"
    artifact.write_bytes(artifact.read_bytes() + b"corrupt")

    with pytest.raises(Exception, match="corrupt|checksum|validation"):
        publisher.publish_semantic_refresh(staging)
    assert publisher.active_semantic_reference() is None


def test_sqlite_reference_transaction_rolls_back_after_artifact_promotion(tmp_path, monkeypatch):
    root = tmp_path / "root"
    _root(root)
    store = DynamicStateStore(root)
    publisher = GenerationPublisher(store)
    _manifest, staging = _build(root, publisher)
    original = store._commit_close
    calls = 0

    def fail_final_commit(connection):
        nonlocal calls
        calls += 1
        if calls == 3:
            raise RuntimeError("injected semantic pointer commit failure")
        original(connection)

    monkeypatch.setattr(store, "_commit_close", fail_final_commit)
    with pytest.raises(RuntimeError, match="pointer commit"):
        publisher.publish_semantic_refresh(staging)
    monkeypatch.setattr(store, "_commit_close", original)

    assert publisher.active_semantic_reference() is None
    recovery = publisher.recover_semantic_artifacts()
    assert recovery["validated_unpublished"]
    artifact_id = recovery["validated_unpublished"][0]
    reference = publisher.resume_semantic_publication(artifact_id)
    assert publisher.active_semantic_reference() == reference


def test_crash_after_promotion_before_reference_commit_is_recoverable(tmp_path, monkeypatch):
    root = tmp_path / "root"
    _root(root)
    publisher = GenerationPublisher(DynamicStateStore(root))
    _manifest, staging = _build(root, publisher)
    original = publisher._finish_semantic_publication

    def crash(*_args):
        raise RuntimeError("simulated process loss after promotion")

    monkeypatch.setattr(publisher, "_finish_semantic_publication", crash)
    with pytest.raises(RuntimeError, match="process loss"):
        publisher.publish_semantic_refresh(staging)
    monkeypatch.setattr(publisher, "_finish_semantic_publication", original)

    assert publisher.active_semantic_reference() is None
    status = publisher.recover_semantic_artifacts()
    artifact_id = status["validated_unpublished"][0]
    reference = publisher.resume_semantic_publication(artifact_id)
    assert publisher.active_semantic_reference() == reference


def test_crash_before_promotion_keeps_staging_recoverable(tmp_path, monkeypatch):
    root = tmp_path / "root"
    _root(root)
    publisher = GenerationPublisher(DynamicStateStore(root))
    _manifest, staging = _build(root, publisher)
    real_replace = os.replace

    def fail_staging_move(source, destination):
        if Path(source) == staging:
            raise OSError("simulated failure before promotion")
        return real_replace(source, destination)

    monkeypatch.setattr("search_engine.indexing.generation_publication.os.replace", fail_staging_move)
    with pytest.raises(PublicationError, match="promotion failed"):
        publisher.publish_semantic_refresh(staging)
    monkeypatch.setattr("search_engine.indexing.generation_publication.os.replace", real_replace)

    status = publisher.recover_semantic_artifacts()
    artifact_id = status["validated_unpublished"][0]
    reference = publisher.resume_semantic_publication(artifact_id)
    assert publisher.active_semantic_reference() == reference


def test_source_content_advance_rejects_semantic_publication(tmp_path):
    root = tmp_path / "root"
    _root(root)
    store = DynamicStateStore(root)
    publisher = GenerationPublisher(store)
    _manifest, staging = _build(root, publisher)
    parent = DeltaGenerationSnapshot.from_base(root)
    submission = validate_submission({"title": "new published", "body": "new content"})
    claim = store.claim_submission(prepare_submission_content(submission))
    document = document_to_dict(preprocess_submission(submission, doc_id=claim.document_id))
    terms = set(document["title_tokens"] + document["body_tokens"] + document["tag_tokens"])
    staged = DeltaIndexBuilder().build(
        [document], reserved_term_ids=store.reserve_term_ids(terms),
        parent_generation=parent, generation_id="g1",
        output_staging_directory=root / "state" / "staging" / "g1",
    )
    publisher.publish(staged, operation_id=claim.operation_id, expected_parent_generation_id="base")

    with pytest.raises(StaleSemanticSourceError):
        publisher.publish_semantic_refresh(staging)
    assert publisher.active_semantic_reference() is None


def test_reader_lease_pins_old_model_and_cleanup_waits_for_release(tmp_path):
    root = tmp_path / "root"
    _root(root)
    publisher = GenerationPublisher(DynamicStateStore(root))
    _manifest, staging = _build(root, publisher, dimension=2)
    first = publisher.publish_semantic_refresh(staging)
    with publisher.capture_snapshot() as old_snapshot:
        _manifest, next_staging = _build(root, publisher, dimension=3)
        second = publisher.publish_semantic_refresh(next_staging)
        assert old_snapshot.semantic_reference == first
        assert second.artifact_id != first.artifact_id
        assert publisher.cleanup_semantic_artifacts(retain_seconds=0) == ()
        assert (root / first.artifact_path).is_dir()
    assert publisher.cleanup_semantic_artifacts(retain_seconds=0) == (first.artifact_id,)
    assert not (root / first.artifact_path).exists()


def test_missing_or_corrupt_active_semantic_artifacts_fail_closed(tmp_path):
    root = tmp_path / "root"
    documents_path = _root(root)
    publisher = GenerationPublisher(DynamicStateStore(root))
    _manifest, staging = _build(root, publisher)
    reference = publisher.publish_semantic_refresh(staging)
    provider = SemanticRetrieverProvider(_provider_service(root, publisher, documents_path))

    with publisher.capture_snapshot() as snapshot:
        artifact = root / reference.artifact_path / "semantic" / "embedding_metadata.json"
        artifact.write_text("{}", encoding="utf-8")
        with pytest.raises(RuntimeError, match="failed validation"):
            provider._load(snapshot)
    with pytest.raises(PublicationError, match="checksum"):
        publisher.validate_active_semantic_reference()


def test_missing_active_model_directory_fails_closed(tmp_path):
    root = tmp_path / "root"
    documents_path = _root(root)
    publisher = GenerationPublisher(DynamicStateStore(root))
    _manifest, staging = _build(root, publisher)
    reference = publisher.publish_semantic_refresh(staging)
    provider = SemanticRetrieverProvider(_provider_service(root, publisher, documents_path))
    with publisher.capture_snapshot() as snapshot:
        import shutil

        shutil.rmtree(root / reference.artifact_path)
        with pytest.raises(RuntimeError, match="missing"):
            provider._load(snapshot)


def test_missing_sqlite_semantic_pointer_does_not_fall_back_to_base(tmp_path):
    root = tmp_path / "root"
    _root(root)
    store = DynamicStateStore(root)
    publisher = GenerationPublisher(store)
    _manifest, staging = _build(root, publisher)
    publisher.publish_semantic_refresh(staging)
    connection = store._transaction()
    connection.execute("DELETE FROM active_semantic_reference WHERE singleton=1")
    store._commit_close(connection)

    with pytest.raises(PublicationError, match="initialized semantic reference"):
        publisher.active_semantic_reference()
    with pytest.raises(PublicationError, match="initialized semantic reference"):
        with publisher.capture_snapshot():
            pass


def test_published_reference_is_captured_and_not_replaced_by_new_refresh(tmp_path):
    root = tmp_path / "root"
    documents_path = _root(root)
    publisher = GenerationPublisher(DynamicStateStore(root))
    # Publish one model, then capture its reference as the old reader view.
    _manifest, staging = _build(root, publisher)
    first = publisher.publish_semantic_refresh(staging)
    provider = SemanticRetrieverProvider(_provider_service(root, publisher, documents_path))
    with publisher.capture_snapshot() as captured:
        assert captured.semantic_reference == first
        assert provider._load(captured).embedding_generation_id == "base"


def test_provider_registers_and_loads_legacy_base_semantic_directory(tmp_path, monkeypatch):
    root = tmp_path / "root"
    documents_path = _root(root)
    directory = root / "indexes" / "semantic"
    model = LsaModel.fit(documents_path, dimension=2, min_df=1)
    model.save(directory)
    build_document_embeddings(documents_path, directory, model)
    publisher = GenerationPublisher(DynamicStateStore(root))
    import search_engine.semantic.retriever_provider as provider_module

    original_load = provider_module.load_embeddings
    loads = []

    def count_loads(path):
        loads.append(path)
        return original_load(path)

    monkeypatch.setattr(provider_module, "load_embeddings", count_loads)
    provider = SemanticRetrieverProvider(_provider_service(root, publisher, documents_path))

    with publisher.capture_snapshot() as snapshot:
        reference = snapshot.semantic_reference
        assert reference is not None
        assert reference.artifact_path == "indexes/semantic"
        assert reference.source_generation_id == "base"
        assert provider._load(snapshot).embedding_generation_id == "base"
    assert len(loads) == 1
