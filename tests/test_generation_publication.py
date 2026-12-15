"""Publication transaction, recovery, and generation pinning tests."""

import json
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from search_engine.dynamic_state import DynamicStateStore
from search_engine.indexing.delta_index import DeltaGenerationSnapshot, DeltaIndexBuilder
from search_engine.indexing.generation_publication import (
    GenerationPublisher,
    PublicationError,
    StaleParentGenerationError,
)
from search_engine.indexing.lexicon import Lexicon
from search_engine.preprocessing.pipeline import document_to_dict
from search_engine.preprocessing.submission import (
    prepare_submission_content,
    preprocess_submission,
    validate_submission,
)


def _root(path):
    path.mkdir(parents=True)
    doc = document_to_dict(
        preprocess_submission(validate_submission({"title": "Base corpus", "body": "seed body"}), doc_id=4)
    )
    documents = path / "data" / "processed" / "documents.jsonl"
    documents.parent.mkdir(parents=True)
    documents.write_text(json.dumps(doc) + "\n", encoding="utf-8")
    Lexicon.build([doc]).save(path)
    return path


def _stage(root, store, *, title, generation_id, parent=None, path=None):
    submission = validate_submission({"title": title, "body": "dynamic payload"})
    prepared = prepare_submission_content(submission)
    claim = store.claim_submission(prepared)
    document = document_to_dict(preprocess_submission(submission, doc_id=claim.document_id))
    terms = set(document["title_tokens"] + document["body_tokens"] + document["tag_tokens"])
    terms.update(("title", "body"))
    term_ids = store.reserve_term_ids(terms)
    parent = parent or DeltaGenerationSnapshot.from_base(root)
    staging = path or (root / "state" / "staging" / generation_id)
    staged = DeltaIndexBuilder().build(
        [document], reserved_term_ids=term_ids, parent_generation=parent,
        generation_id=generation_id, output_staging_directory=staging,
    )
    return claim, staged, parent


def test_initial_base_pointer_and_publish(tmp_path):
    root = _root(tmp_path / "root")
    store = DynamicStateStore(root)
    publisher = GenerationPublisher(store)
    assert publisher.active_generation_id() == "base"
    claim, staged, parent = _stage(root, store, title="First dynamic", generation_id="g1")

    published = publisher.publish(
        staged, operation_id=claim.operation_id, expected_parent_generation_id="base"
    )

    assert published.generation_id == "g1"
    assert publisher.active_generation_id() == "g1"
    assert store.get_operation(claim.operation_id).state == "published"
    assert publisher.load_active().document_store.doc_ids() == [4, claim.document_id]


def test_base_generation_reuses_allocator_validation_without_a_second_corpus_parse(
    tmp_path, monkeypatch
):
    root = _root(tmp_path / "root")
    store = DynamicStateStore(root)

    import backend.search_engine.indexing.delta_index as delta_index

    def unexpected_rescan(_path):
        raise AssertionError("base corpus was parsed again after allocator validation")

    monkeypatch.setattr(delta_index, "iter_base_documents", unexpected_rescan)
    snapshot = GenerationPublisher(store).load_active()

    assert snapshot.document_store.doc_ids() == [4]
    assert snapshot.document_store.get_many([4])[4]["title"] == "Base corpus"


def test_generation_document_store_exposes_base_ranking_metadata_without_body_reads(tmp_path):
    root = _root(tmp_path / "root")
    documents_path = root / "data" / "processed" / "documents.jsonl"
    document = json.loads(documents_path.read_text(encoding="utf-8"))
    document["score"] = 8
    document["view_count"] = 120
    documents_path.write_text(json.dumps(document) + "\n", encoding="utf-8")
    # Rebuild the matching Lexicon-free state only after changing corpus bytes.
    state = DynamicStateStore(root)
    snapshot = GenerationPublisher(state).load_active()

    assert snapshot.document_store.get_metadata_many([4]) == {
        4: {"score": 8, "view_count": 120}
    }


def test_publication_state_rolls_back_and_promoted_generation_can_resume(tmp_path, monkeypatch):
    root = _root(tmp_path / "root")
    store = DynamicStateStore(root)
    publisher = GenerationPublisher(store)
    claim, staged, parent = _stage(root, store, title="Recover me", generation_id="g1")
    original = store.mark_operation_published_in_transaction

    def fail(*args, **kwargs):
        raise RuntimeError("simulated failure inside publication transaction")

    monkeypatch.setattr(store, "mark_operation_published_in_transaction", fail)
    with pytest.raises(RuntimeError, match="simulated failure"):
        publisher.publish(staged, operation_id=claim.operation_id, expected_parent_generation_id="base")
    assert publisher.active_generation_id() == "base"
    assert store.get_operation(claim.operation_id).state == "pending"

    monkeypatch.setattr(store, "mark_operation_published_in_transaction", original)
    recovered = publisher.resume_unpublished("g1", parent_generation=parent)
    assert recovered.generation_id == "g1"
    assert publisher.active_generation_id() == "g1"
    assert store.get_operation(claim.operation_id).state == "published"


def test_stale_parent_conflict_does_not_replace_active_generation(tmp_path):
    root = _root(tmp_path / "root")
    store = DynamicStateStore(root)
    publisher = GenerationPublisher(store)
    claim1, staged1, base = _stage(root, store, title="First", generation_id="g1")
    claim2, staged2, _ = _stage(root, store, title="Second", generation_id="g2")
    publisher.publish(staged1, operation_id=claim1.operation_id, expected_parent_generation_id="base")

    with pytest.raises(StaleParentGenerationError):
        publisher.publish(staged2, operation_id=claim2.operation_id, expected_parent_generation_id="base")
    assert publisher.active_generation_id() == "g1"
    assert store.get_operation(claim2.operation_id).state == "pending"


def test_concurrent_publishers_have_one_winner(tmp_path):
    root = _root(tmp_path / "root")
    store = DynamicStateStore(root)
    publisher = GenerationPublisher(store)
    pairs = [
        _stage(root, store, title=f"Concurrent {i}", generation_id=f"g{i}")
        for i in (1, 2)
    ]
    barrier = threading.Barrier(2)
    outcomes = []

    def publish_one(pair):
        claim, staged, _parent = pair
        barrier.wait()
        try:
            publisher.publish(staged, operation_id=claim.operation_id, expected_parent_generation_id="base")
            outcomes.append("published")
        except StaleParentGenerationError:
            outcomes.append("stale")

    threads = [threading.Thread(target=publish_one, args=(pair,)) for pair in pairs]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)
        assert not thread.is_alive()
    assert sorted(outcomes) == ["published", "stale"]
    assert publisher.active_generation_id() in {"g1", "g2"}


def test_reader_lease_keeps_one_snapshot_across_pointer_advance(tmp_path):
    root = _root(tmp_path / "root")
    store = DynamicStateStore(root)
    publisher = GenerationPublisher(store)
    claim1, staged1, _ = _stage(root, store, title="First", generation_id="g1")
    publisher.publish(staged1, operation_id=claim1.operation_id, expected_parent_generation_id="base")
    with publisher.capture_snapshot() as captured_snapshot:
        captured = captured_snapshot.generation_id
        claim2, staged2, parent = _stage(
            root, store, title="Second", generation_id="g2",
            parent=publisher.load_active(),
        )
        publisher.publish(staged2, operation_id=claim2.operation_id, expected_parent_generation_id="g1")
        assert publisher.active_generation_id() == "g2"
        assert captured == "g1"
        assert captured_snapshot.generation_id == "g1"
    assert parent.generation_id == "g1"


def test_active_generation_artifact_corruption_fails_closed(tmp_path):
    root = _root(tmp_path / "root")
    store = DynamicStateStore(root)
    publisher = GenerationPublisher(store)
    claim, staged, _ = _stage(root, store, title="Corrupt later", generation_id="g1")
    published = publisher.publish(staged, operation_id=claim.operation_id, expected_parent_generation_id="base")
    artifact = published.generation_directory / "data" / "processed" / "documents.jsonl"
    artifact.write_text("{}\n", encoding="utf-8")

    with pytest.raises(ValueError, match="corrupt|checksum|manifest"):
        publisher.load_active()


def test_recovery_classifies_promoted_unpublished_generation(tmp_path, monkeypatch):
    root = _root(tmp_path / "root")
    store = DynamicStateStore(root)
    publisher = GenerationPublisher(store)
    claim, staged, parent = _stage(root, store, title="Recover classification", generation_id="g1")
    original = store.mark_operation_published_in_transaction
    monkeypatch.setattr(store, "mark_operation_published_in_transaction", lambda *a, **k: (_ for _ in ()).throw(RuntimeError()))
    with pytest.raises(RuntimeError):
        publisher.publish(staged, operation_id=claim.operation_id, expected_parent_generation_id="base")
    monkeypatch.setattr(store, "mark_operation_published_in_transaction", original)

    result = publisher.recover(lambda generation_id: parent)
    assert result["validated_unpublished"] == ("g1",)
    assert result["invalid"] == ()
    assert result["missing"] == ()
    assert publisher.active_generation_id() == "base"


def test_recovery_never_fails_an_already_published_operation(tmp_path):
    root = _root(tmp_path / "root")
    store = DynamicStateStore(root)
    publisher = GenerationPublisher(store)
    claim, staged, parent = _stage(root, store, title="Already published", generation_id="g1")
    publisher.publish(
        staged, operation_id=claim.operation_id,
        expected_parent_generation_id=parent.generation_id,
    )

    outcome = publisher.fail_unrecoverable_unpublished(
        "g1",
        operation_id=claim.operation_id,
        expected_parent_generation_id=parent.generation_id,
        worker_lease_id="expired-worker-token",
        reason="late invalid-artifact report",
    )

    assert outcome == "already_published"
    assert store.get_operation(claim.operation_id).state == "published"
    assert publisher.active_generation_id() == "g1"


def test_concurrent_invalid_recovery_is_idempotent_and_fenced(tmp_path, monkeypatch):
    root = _root(tmp_path / "root")
    store = DynamicStateStore(root)
    publisher = GenerationPublisher(store)
    claim, staged, parent = _stage(root, store, title="Invalid concurrent", generation_id="g1")
    original = store.mark_operation_published_in_transaction
    monkeypatch.setattr(
        store,
        "mark_operation_published_in_transaction",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("simulated interruption")),
    )
    with pytest.raises(RuntimeError, match="simulated interruption"):
        publisher.publish(
            staged, operation_id=claim.operation_id,
            expected_parent_generation_id=parent.generation_id,
        )
    monkeypatch.setattr(store, "mark_operation_published_in_transaction", original)
    artifact = root / "indexes" / "dynamic" / "generations" / "g1" / "data" / "processed" / "documents.jsonl"
    artifact.write_text("invalid\n", encoding="utf-8")

    with store.operation_worker(claim.operation_id) as stale_worker:
        assert stale_worker
        stale_token = stale_worker.lease_id
    with store.operation_worker(claim.operation_id) as worker:
        assert worker
        args = {
            "generation_id": "g1",
            "operation_id": claim.operation_id,
            "expected_parent_generation_id": parent.generation_id,
            "worker_lease_id": worker.lease_id,
            "reason": "artifact failed validation",
        }
        assert publisher.fail_unrecoverable_unpublished(
            **{**args, "worker_lease_id": stale_token}
        ) == "lease_lost"
        assert store.get_operation(claim.operation_id).state == "pending"
        barrier = threading.Barrier(2)

        def recover():
            barrier.wait()
            return publisher.fail_unrecoverable_unpublished(**args)

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(lambda _i: recover(), range(2)))

    assert sorted(outcomes) == ["already_failed", "failed"]
    assert store.get_operation(claim.operation_id).state == "failed"
    assert publisher.active_generation_id() == "base"

