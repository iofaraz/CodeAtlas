"""Autocomplete behavior over immutable, published Lexicon generations."""

import json
import multiprocessing
import threading

import pytest

from backend.search_engine.autocomplete import GenerationAwareAutocompleteService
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


class BlockingSignal:
    def __init__(self, entered, resume):
        self.entered, self.resume = entered, resume


def _doc(title, body, doc_id):
    submission = validate_submission({"title": title, "body": body})
    return document_to_dict(preprocess_submission(submission, doc_id=doc_id))


def _root(path):
    path.mkdir(parents=True)
    docs = [_doc("prechanged prebase", "base content", 1), _doc("prebase", "other content", 2)]
    documents = path / "data" / "processed" / "documents.jsonl"
    documents.parent.mkdir(parents=True)
    documents.write_text("".join(json.dumps(document) + "\n" for document in docs), encoding="utf-8")
    lexicon = Lexicon.build(docs)
    lexicon.save(path)
    return docs


def _stage(root, store, title, generation_id, parent):
    submission = validate_submission({"title": title, "body": "dynamic body"})
    claim = store.claim_submission(prepare_submission_content(submission))
    document = document_to_dict(preprocess_submission(submission, doc_id=claim.document_id))
    terms = set(document["title_tokens"] + document["body_tokens"] + document["tag_tokens"])
    reserved = store.reserve_term_ids(terms)
    snapshot = DeltaIndexBuilder().build(
        [document], reserved_term_ids=reserved, parent_generation=parent,
        generation_id=generation_id,
        output_staging_directory=root / "state" / "staging" / generation_id,
    )
    return claim, snapshot


def _publish_in_child(root, staging, generation_id, operation_id, output):
    store = DynamicStateStore(root)
    publisher = GenerationPublisher(store)
    parent = publisher.load_active()
    staged = DeltaGenerationSnapshot.load(
        root, staging, generation_id=generation_id, parent_generation=parent
    )
    publisher.publish(
        staged, operation_id=operation_id,
        expected_parent_generation_id=parent.generation_id,
    )
    output.put("published")


def _service(root, *, publisher=None):
    return GenerationAwareAutocompleteService(
        publisher or GenerationPublisher(DynamicStateStore(root)),
        normalizer=QueryProcessor().normalize,
        generation_cache_size=3,
    )


def _published_dynamic_root(tmp_path):
    root = tmp_path / "root"
    _root(root)
    store = DynamicStateStore(root)
    publisher = GenerationPublisher(store)
    claim, staged = _stage(
        root, store, "prechanged predynamic", "g1",
        DeltaGenerationSnapshot.from_base(root),
    )
    publisher.publish(staged, operation_id=claim.operation_id, expected_parent_generation_id="base")
    return root, store, publisher, claim


def test_base_only_dynamic_terms_prefix_ranking_and_updated_df(tmp_path):
    root = tmp_path / "root"
    _root(root)
    store = DynamicStateStore(root)
    service = _service(root, publisher=GenerationPublisher(store))
    assert service.suggest("PRE", 10) == ["prebase", "prechanged"]

    parent = DeltaGenerationSnapshot.from_base(root)
    claim, staged = _stage(root, store, "prechanged predynamic", "g1", parent)
    publisher = GenerationPublisher(store)
    publisher.publish(staged, operation_id=claim.operation_id, expected_parent_generation_id="base")
    service.publisher = publisher

    suggestions = service.suggest("pre", 10)
    assert suggestions == ["prebase", "prechanged", "predynamic"]
    snapshot = publisher.load_active()
    assert snapshot.combined_lexicon.get_document_frequency(
        snapshot.combined_lexicon.get_term_id("prechanged")
    ) == 2
    assert snapshot.combined_lexicon.get_document_frequency(
        snapshot.combined_lexicon.get_term_id("predynamic")
    ) == 1


def test_reserved_and_staged_terms_are_not_suggested(tmp_path):
    root, store, publisher, _claim = _published_dynamic_root(tmp_path)
    service = _service(root, publisher=publisher)
    store.reserve_term_ids(["presecret"])
    assert "presecret" not in service.suggest("pre", 20)

    parent = publisher.load_active()
    claim, _staged = _stage(root, store, "prestageonly", "g2", parent)
    assert "prestageonly" not in service.suggest("pre", 20)
    assert store.get_operation(claim.operation_id).state == "pending"
    assert publisher.active_generation_id() == "g1"


def test_cache_is_generation_keyed_and_reuses_same_generation_trie(tmp_path):
    root, _store, publisher, _claim = _published_dynamic_root(tmp_path)
    service = _service(root, publisher=publisher)
    service.suggest("pre")
    first = service._services["g1"]
    service.suggest("pre")
    assert service._services["g1"] is first

    parent = publisher.load_active()
    claim, staged = _stage(root, _store, "preanother", "g2", parent)
    publisher.publish(staged, operation_id=claim.operation_id, expected_parent_generation_id="g1")
    service.suggest("pre")
    assert service.cached_generation_ids[-1] == "g2"
    assert service._services["g2"] is not first


def test_snapshot_lease_released_on_success_and_failure(tmp_path, monkeypatch):
    root, store, publisher, _claim = _published_dynamic_root(tmp_path)
    service = _service(root, publisher=publisher)
    assert service.suggest("pre")
    connection = store._connect()
    assert connection.execute("SELECT COUNT(*) FROM generation_reader_leases").fetchone()[0] == 0
    connection.close()

    monkeypatch.setattr(service, "_for_snapshot", lambda _snapshot: (_ for _ in ()).throw(RuntimeError("injected")))
    with pytest.raises(RuntimeError, match="injected"):
        service.suggest("pre")
    connection = store._connect()
    assert connection.execute("SELECT COUNT(*) FROM generation_reader_leases").fetchone()[0] == 0
    connection.close()


def test_request_keeps_captured_generation_during_other_process_publication(tmp_path, monkeypatch):
    root, store, publisher, _claim1 = _published_dynamic_root(tmp_path)
    parent = publisher.load_active()
    claim2, staged2 = _stage(root, store, "processnew", "g2", parent)
    entered, resume = threading.Event(), threading.Event()
    service = _service(root, publisher=publisher)
    original = service._for_snapshot

    def pause(snapshot):
        entered.set()
        assert resume.wait(30)
        return original(snapshot)

    monkeypatch.setattr(service, "_for_snapshot", pause)
    result = []
    search = threading.Thread(target=lambda: result.extend(service.suggest("process")))
    search.start()
    assert entered.wait(10)

    context = multiprocessing.get_context("spawn")
    output = context.Queue()
    process = context.Process(
        target=_publish_in_child,
        args=(str(root), str(staged2.generation_directory), "g2", claim2.operation_id, output),
    )
    process.start()
    process.join(30)
    assert process.exitcode == 0
    assert output.get(timeout=5) == "published"
    resume.set()
    search.join(30)
    assert not search.is_alive()
    assert result == []
    monkeypatch.setattr(service, "_for_snapshot", original)
    assert service.suggest("process") == ["processnew"]


@pytest.mark.parametrize("prefix,limit,expected", [("PRE", 1, ["prebase"]), ("pre", 0, []), ("   ", 5, [])])
def test_normalization_limit_and_response_contract(tmp_path, prefix, limit, expected):
    root = tmp_path / "root"
    _root(root)
    service = _service(root)
    assert service.suggest(prefix, limit) == expected


@pytest.mark.parametrize("prefix,limit,error", [(None, 5, TypeError), ("pre", True, TypeError), ("pre", -1, ValueError)])
def test_existing_validation_contract_is_preserved(tmp_path, prefix, limit, error):
    root = tmp_path / "root"
    _root(root)
    with pytest.raises(error):
        _service(root).suggest(prefix, limit)
