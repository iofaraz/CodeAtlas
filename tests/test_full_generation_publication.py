"""Safety tests for atomic full-corpus generation activation."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from search_engine.autocomplete.trie import Trie
from search_engine.autocomplete.trie_storage import save_trie
from search_engine.dynamic_state import DynamicStateStore
from search_engine.indexing.barrels.barrel_generator import BarrelGenerator
from search_engine.indexing.barrels.barrel_metadata import BarrelMetadata, DEFAULT_METADATA_FILENAME
from search_engine.indexing.barrels.barrel_storage import BarrelStorage
from search_engine.indexing.delta_index import DeltaGenerationSnapshot, DeltaIndexBuilder
from search_engine.indexing.forward_index import ForwardIndex
from search_engine.indexing.generation_publication import GenerationPublisher, PublicationError
from search_engine.indexing.inverted_index import InvertedIndex
from search_engine.indexing.lexicon import Lexicon
from search_engine.preprocessing.pipeline import document_to_dict
from search_engine.preprocessing.submission import (
    prepare_submission_content,
    preprocess_submission,
    validate_submission,
)
from search_engine.query import LexiconLookup, QueryProcessor
from search_engine.search import (
    CandidateRetriever,
    DocumentStore,
    Ranker,
    ResultHydrator,
    SearchService,
)
from search_engine.semantic.retriever_provider import SemanticRetrieverProvider
from search_engine.autocomplete.autocomplete_service import GenerationAwareAutocompleteService
from search_engine.semantic.document_embeddings import build_document_embeddings
from search_engine.semantic.embedding_storage import load_embeddings
from search_engine.semantic.lsa_model import LsaModel


def _documents(doc_ids: list[int], prefix: str) -> list[dict]:
    rows = []
    for index, doc_id in enumerate(doc_ids):
        payload = validate_submission({
            "title": f"{prefix} graph search {index}",
            "body": f"{prefix} tree graph traversal search vector {index}",
            "tags": ["graph", "search"],
        })
        rows.append(document_to_dict(preprocess_submission(payload, doc_id=doc_id)))
    return rows


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _build_generation(root: Path, generation_id: str, doc_ids: list[int], prefix: str) -> Path:
    docs = _documents(doc_ids, prefix)
    documents_path = root / "data" / "processed" / "documents.jsonl"
    documents_path.parent.mkdir(parents=True, exist_ok=True)
    documents_path.write_text(
        "".join(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n" for row in docs),
        encoding="utf-8",
    )
    lexicon = Lexicon.build(docs)
    lexicon.save(root)
    forward = ForwardIndex.build(docs, lexicon)
    forward.validate(lexicon)
    forward.save(root)
    inverted = InvertedIndex()
    inverted.build_from_forward_records(
        {"doc_id": doc_id, "terms": [entry.to_dict() for entry in forward.get_document_terms(doc_id)]}
        for doc_id in forward.doc_ids()
    )
    inverted.save(root)
    barrels_path = root / "indexes" / "barrels"
    BarrelGenerator(root / "indexes" / "inverted" / "inverted_index.jsonl", barrels_path, 1000).generate()

    semantic = root / "indexes" / "semantic"
    model = LsaModel.fit(documents_path, dimension=2, min_df=1, max_terms=200)
    model.save(semantic)
    assert build_document_embeddings(
        documents_path, semantic, model, corpus_generation_id="base"
    ) == len(docs)

    trie = Trie()
    for term, term_id in lexicon.term_to_id.items():
        trie.insert(term, lexicon.document_frequency[term_id])
    save_trie(trie, root / "indexes" / "autocomplete" / "trie.jsonl")

    artifacts = []
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        relative = path.relative_to(root).as_posix()
        artifacts.append({"path": relative, "size_bytes": path.stat().st_size, "sha256": _sha(path)})
    manifest = {
        "format_version": 1,
        "generation_id": generation_id,
        "runtime_content_generation_id": "base",
        "corpus_sha256": _sha(documents_path),
        "document_count": len(docs),
        "indexes": {
            "lexicon_terms": len(lexicon.term_to_id),
            "forward_documents": len(forward),
            "semantic_vectors": len(docs),
        },
        "artifacts": artifacts,
    }
    (root / "generation_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return root


def _make_root(path: Path, prefix: str = "old") -> Path:
    _build_generation(path, "fixture", [2, 4, 6, 8], prefix)
    return path


def _register_legacy_semantic(publisher: GenerationPublisher, root: Path) -> None:
    semantic = root / "indexes" / "semantic"
    metadata = load_embeddings(semantic).metadata
    model = LsaModel.load(semantic)
    publisher.register_base_semantic_reference(
        model_name=model.name,
        model_version=model.version,
        dimension=model.dimension,
        artifact_directory=semantic,
        metadata_sha256=_sha(semantic / "embedding_metadata.json"),
    )
    return publisher.active_semantic_reference()


def test_full_generation_activation_switches_corpus_indexes_and_semantics_atomically(tmp_path):
    root = _make_root(tmp_path / "root")
    candidate = _build_generation(tmp_path / "candidate", "full-next", [101, 102, 103, 104], "new")
    # A build bundle can carry operational files outside its artifact manifest;
    # publication must copy only the manifest-declared corpus/index payload.
    (candidate / "prepare_stage.py").write_text("# staging helper\n", encoding="utf-8")
    (candidate / "state").mkdir()
    (candidate / "state" / "dynamic-content.sqlite3").write_bytes(b"staging-only")
    state = DynamicStateStore(root)
    publisher = GenerationPublisher(state)
    _register_legacy_semantic(publisher, root)

    old_snapshot = publisher.load_active()
    old_barrels = root / "indexes" / "barrels"
    service = SearchService(
        query_processor=QueryProcessor(),
        lexicon_lookup=LexiconLookup(),
        candidate_retriever=CandidateRetriever(),
        ranker=Ranker(),
        result_hydrator=ResultHydrator(),
        lexicon=old_snapshot.base_lexicon,
        barrel_storage=BarrelStorage(old_barrels),
        barrel_metadata=BarrelMetadata.load(old_barrels / DEFAULT_METADATA_FILENAME),
        document_store=old_snapshot.document_store,
        total_documents=old_snapshot.document_store.document_count,
        generation_publisher=publisher,
    )

    active = publisher.publish_full_generation(
        candidate, expected_active_generation_id="base"
    )

    assert publisher.active_generation_id() == "full-next"
    assert active.generation_id == "full-next"
    assert active.base_root == root / "indexes" / "corpus-generations" / "full-next"
    assert not (active.base_root / "prepare_stage.py").exists()
    assert not (active.base_root / "state" / "dynamic-content.sqlite3").exists()
    assert active.document_store.doc_ids() == [101, 102, 103, 104]
    reference = publisher.active_semantic_reference()
    assert reference is not None and reference.source_generation_id == "full-next"
    metadata = load_embeddings(active.base_root / "indexes" / "semantic").metadata
    assert metadata["corpus_generation_id"] == "full-next"
    assert (root / "data" / "processed" / "documents.jsonl").is_file()
    assert BarrelMetadata.load(
        active.base_root / "indexes" / "barrels" / DEFAULT_METADATA_FILENAME
    ).total_terms > 0
    assert {result.doc_id for result in service.search("new graph", 10)} == {101, 102, 103, 104}
    assert GenerationAwareAutocompleteService(publisher).suggest("new")
    semantic = SemanticRetrieverProvider(service)
    with publisher.capture_snapshot() as pinned:
        semantic_results = semantic.search_with_snapshot("new graph", 10, pinned)
    assert semantic_results
    assert all(result.doc_id in {101, 102, 103, 104} for result in semantic_results)


def test_failed_candidate_validation_leaves_active_generation_and_candidate_intact(tmp_path):
    root = _make_root(tmp_path / "root")
    candidate = _build_generation(tmp_path / "candidate", "bad-next", [101, 102, 103, 104], "new")
    forward = candidate / "indexes" / "forward" / "forward_index.jsonl"
    forward.write_text(forward.read_text(encoding="utf-8") + " ", encoding="utf-8")
    state = DynamicStateStore(root)
    publisher = GenerationPublisher(state)
    before = publisher.active_generation_id()

    with pytest.raises(PublicationError, match="checksum"):
        publisher.publish_full_generation(candidate, expected_active_generation_id=before)

    assert publisher.active_generation_id() == before
    assert candidate.is_dir() and forward.is_file()


def test_interrupted_promotion_is_invisible_and_retry_recovers_after_restart(tmp_path):
    root = _make_root(tmp_path / "root")
    candidate = _build_generation(tmp_path / "candidate", "recover-next", [101, 102, 103, 104], "new")
    state = DynamicStateStore(root)
    publisher = GenerationPublisher(state)
    _register_legacy_semantic(publisher, root)

    def interrupt(_directory):
        raise RuntimeError("simulated crash after immutable promotion")

    with pytest.raises(RuntimeError, match="simulated crash"):
        publisher.publish_full_generation(
            candidate, expected_active_generation_id="base", after_promotion=interrupt
        )
    assert publisher.active_generation_id() == "base"
    assert publisher.recover_full_generations()["orphaned_valid"] == ("recover-next",)

    restarted = GenerationPublisher(DynamicStateStore(root))
    assert restarted.active_generation_id() == "base"
    resumed = restarted.publish_full_generation(
        candidate, expected_active_generation_id="base"
    )
    assert resumed.generation_id == "recover-next"
    assert restarted.active_generation_id() == "recover-next"


def test_reader_lease_keeps_old_corpus_available_during_activation(tmp_path):
    root = _make_root(tmp_path / "root")
    candidate = _build_generation(tmp_path / "candidate", "read-next", [101, 102, 103, 104], "new")
    state = DynamicStateStore(root)
    publisher = GenerationPublisher(state)
    _register_legacy_semantic(publisher, root)

    with publisher.capture_snapshot() as old_snapshot:
        old_root = old_snapshot.base_root
        result = publisher.publish_full_generation(
            candidate, expected_active_generation_id="base"
        )
        assert result.generation_id == "read-next"
        assert old_snapshot.generation_id == "base"
        old_doc = old_snapshot.document_store.get_many([2])[2]
        assert old_doc["title"].startswith("old graph")
        assert old_root == root
        assert (old_root / "data" / "processed" / "documents.jsonl").is_file()


def test_rollback_restores_previous_corpus_and_semantic_reference(tmp_path):
    root = _make_root(tmp_path / "root")
    candidate = _build_generation(tmp_path / "candidate", "rollback-next", [101, 102, 103, 104], "new")
    state = DynamicStateStore(root)
    publisher = GenerationPublisher(state)
    previous_reference = _register_legacy_semantic(publisher, root)

    publisher.publish_full_generation(candidate, expected_active_generation_id="base")
    restored = publisher.rollback_full_generation(
        "rollback-next", expected_active_generation_id="rollback-next"
    )

    assert publisher.active_generation_id() == "base"
    assert restored.document_store.doc_ids() == [2, 4, 6, 8]
    assert publisher.active_semantic_reference().artifact_id == previous_reference.artifact_id
    assert (root / "indexes" / "corpus-generations" / "rollback-next").is_dir()


def test_rollback_restores_keyword_only_generation_without_semantic_reference(tmp_path):
    root = _make_root(tmp_path / "root")
    candidate = _build_generation(tmp_path / "candidate", "rollback-keyword-only", [101, 102, 103, 104], "new")
    publisher = GenerationPublisher(DynamicStateStore(root))

    publisher.publish_full_generation(candidate, expected_active_generation_id="base")
    restored = publisher.rollback_full_generation(
        "rollback-keyword-only", expected_active_generation_id="rollback-keyword-only"
    )

    assert restored.generation_id == "base"
    assert publisher.active_semantic_reference() is None
    with publisher.store._connect() as connection:
        assert connection.execute(
            "SELECT initialized FROM semantic_state WHERE singleton=1"
        ).fetchone()[0] == 0


def test_delta_submission_publication_still_works_after_full_generation(tmp_path):
    root = _make_root(tmp_path / "root")
    candidate = _build_generation(tmp_path / "candidate", "delta-next", [101, 102, 103, 104], "new")
    state = DynamicStateStore(root)
    publisher = GenerationPublisher(state)
    _register_legacy_semantic(publisher, root)
    publisher.publish_full_generation(candidate, expected_active_generation_id="base")

    submission = validate_submission({"title": "After full switch", "body": "delta compatible"})
    prepared = prepare_submission_content(submission)
    claim = state.claim_submission(prepared)
    document = document_to_dict(preprocess_submission(submission, doc_id=claim.document_id))
    terms = set(document["title_tokens"] + document["body_tokens"] + document["tag_tokens"])
    reserved = state.reserve_term_ids(terms)
    parent = publisher.load_active()
    staged = DeltaIndexBuilder().build(
        [document], reserved_term_ids=reserved, parent_generation=parent,
        generation_id="after-full-delta",
        output_staging_directory=root / "state" / "staging" / "after-full-delta",
    )
    published = publisher.publish(
        staged, operation_id=claim.operation_id,
        expected_parent_generation_id=parent.generation_id,
    )

    assert published.generation_id == "after-full-delta"
    assert claim.document_id in published.document_store.doc_ids()
    assert published.base_root == root / "indexes" / "corpus-generations" / "delta-next"


def test_restart_resolves_the_committed_generation_and_rollback_history(tmp_path):
    root = _make_root(tmp_path / "root")
    candidate = _build_generation(tmp_path / "candidate", "restart-next", [101, 102, 103, 104], "new")
    state = DynamicStateStore(root)
    publisher = GenerationPublisher(state)
    _register_legacy_semantic(publisher, root)
    publisher.publish_full_generation(candidate, expected_active_generation_id="base")

    restarted = GenerationPublisher(DynamicStateStore(root))

    assert restarted.active_generation_id() == "restart-next"
    assert restarted.load_active().base_root == root / "indexes" / "corpus-generations" / "restart-next"
    assert restarted.recover_full_generations()["active"] == ("restart-next",)
