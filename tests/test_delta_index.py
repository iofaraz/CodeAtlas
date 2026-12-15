"""Generation-scoped dynamic document and index storage tests."""

import json
import shutil
import uuid

import pytest

from search_engine.dynamic_state import DynamicStateStore
from search_engine.indexing.barrels.barrel_storage import BarrelStorage
from search_engine.indexing.delta_index import (
    DELTA_BARREL_REL_PATH,
    DELTA_DOCUMENTS_REL_PATH,
    DELTA_FORWARD_REL_PATH,
    DELTA_INVERTED_REL_PATH,
    DeltaBarrelStore,
    DeltaGenerationSnapshot,
    DeltaIndexBuilder,
    DeltaInvertedIndex,
)
from search_engine.indexing.inverted_index import InvertedIndex
from search_engine.indexing.lexicon import Lexicon
from search_engine.preprocessing.pipeline import document_to_dict
from search_engine.preprocessing.submission import (
    prepare_submission_content,
    preprocess_submission,
    validate_submission,
)


def _make_root(root):
    base = document_to_dict(
        preprocess_submission(
            validate_submission(
                {
                    "title": "Base common",
                    "body": "Reference data",
                    "tags": ["python"],
                }
            ),
            doc_id=3,
        )
    )
    documents = root / "data" / "processed" / "documents.jsonl"
    documents.parent.mkdir(parents=True)
    documents.write_text(json.dumps(base, ensure_ascii=False) + "\n", encoding="utf-8")
    Lexicon.build([base]).save(root)
    return root


def _make_document(doc_id, title, body, tags):
    return document_to_dict(
        preprocess_submission(
            validate_submission({"title": title, "body": body, "tags": tags}),
            doc_id=doc_id,
        )
    )


def _empty_import_document(doc_id):
    return {
        "doc_id": doc_id,
        "title": "",
        "body": "",
        "tags": [],
        "score": 0,
        "view_count": 0,
        "creation_date": None,
        "accepted_answer_id": None,
        "title_tokens": [],
        "body_tokens": [],
        "tag_tokens": [],
        "normalized_title": "",
        "normalized_body": "",
        "document_length": 0,
        "title_word_count": 0,
        "body_word_count": 0,
        "document_length_words": 0,
    }


def _reservations(root, documents):
    state = DynamicStateStore(root)
    reserved_ids = []
    for number in range(len(documents)):
        claim = state.claim_submission(
            prepare_submission_content(
                validate_submission(
                    {
                        "title": f"allocator reservation {uuid.uuid4().hex}-{number}",
                        "body": f"body {number}",
                    }
                )
            )
        )
        reserved_ids.append(claim.document_id)
    terms = {
        token
        for document in documents
        for field in ("title_tokens", "body_tokens", "tag_tokens")
        for token in document[field]
    }
    term_ids = state.reserve_term_ids(sorted(terms))
    return reserved_ids, term_ids


def _build(root, documents, path, *, parent=None, generation_id="g1", capacity=32):
    parent = parent or DeltaGenerationSnapshot.from_base(root, generation_id="base-gen")
    ids, term_ids = _reservations(root, documents)
    # The allocator's document IDs are authoritative; replace fixture IDs with
    # those reservations and keep serialized documents canonical.
    reserved_documents = []
    for document, doc_id in zip(documents, ids):
        updated = dict(document)
        updated["doc_id"] = doc_id
        reserved_documents.append(updated)
    snapshot = DeltaIndexBuilder(barrel_capacity=capacity).build(
        reserved_documents,
        reserved_term_ids=term_ids,
        parent_generation=parent,
        generation_id=generation_id,
        output_staging_directory=path,
    )
    return snapshot, reserved_documents


def test_build_preserves_document_schema_ids_tf_df_and_inverse_indexes(tmp_path):
    root = _make_root(tmp_path / "data-root")
    docs = [
        _make_document(100, "Shared shared common", "Shared body", ["shared", "python"]),
        _make_document(101, "Shared other", "Common body", ["python"]),
    ]
    snapshot, docs = _build(root, docs, tmp_path / "staging" / "g1")

    document_path = snapshot.generation_directory / DELTA_DOCUMENTS_REL_PATH
    stored = [json.loads(line) for line in document_path.read_text(encoding="utf-8").splitlines()]
    assert [row["doc_id"] for row in stored] == sorted(row["doc_id"] for row in docs)
    assert set(stored[0]) == set(document_to_dict(preprocess_submission(
        validate_submission({"title": "schema", "body": "check"}), doc_id=999
    )))
    assert snapshot.delta_forward_index.index.doc_ids() == [row["doc_id"] for row in docs]
    assert snapshot.delta_inverted_index.validate_against_forward(
        snapshot.delta_forward_index, snapshot.combined_lexicon
    )

    shared_id = snapshot.combined_lexicon.get_term_id("shared")
    common_id = snapshot.combined_lexicon.get_term_id("common")
    python_id = snapshot.combined_lexicon.get_term_id("python")
    first_terms = {
        entry.term_id: entry
        for entry in snapshot.delta_forward_index.index.get_document_terms(docs[0]["doc_id"])
    }
    assert (first_terms[shared_id].title_tf, first_terms[shared_id].body_tf, first_terms[shared_id].tag_tf) == (2, 1, 1)
    assert snapshot.combined_lexicon.get_document_frequency(shared_id) == 2
    assert snapshot.combined_lexicon.get_document_frequency(common_id) == 3
    assert snapshot.combined_lexicon.get_document_frequency(python_id) == 3
    postings = snapshot.delta_inverted_index.index.get_postings(shared_id)
    assert [posting["doc_id"] for posting in postings] == [row["doc_id"] for row in docs]
    assert postings[0]["title_tf"] == first_terms[shared_id].title_tf


def test_document_store_reads_base_and_selected_generation_chain(tmp_path):
    root = _make_root(tmp_path / "data-root")
    first, docs_one = _build(
        root,
        [_make_document(50, "First dynamic", "First body", ["python"])],
        tmp_path / "staging" / "g1",
    )
    second, docs_two = _build(
        root,
        [_make_document(51, "Second dynamic", "Second body", ["python"])],
        tmp_path / "staging" / "g2",
        parent=first,
        generation_id="g2",
    )

    found = second.document_store.get_many([3, docs_one[0]["doc_id"], docs_two[0]["doc_id"]])
    assert set(found) == {3, docs_one[0]["doc_id"], docs_two[0]["doc_id"]}
    assert [doc_id for doc_id, _ in second.document_store.iter_documents()] == sorted(found)
    python_id = second.combined_lexicon.get_term_id("python")
    merged_postings = second.load_delta_postings([python_id])[python_id]
    assert [posting["doc_id"] for posting in merged_postings["postings"]] == [
        docs_one[0]["doc_id"],
        docs_two[0]["doc_id"],
    ]
    with pytest.raises(ValueError, match="selected parent"):
        DeltaGenerationSnapshot.load(
            root,
            second.generation_directory,
            generation_id="g2",
            parent_generation=DeltaGenerationSnapshot.from_base(root, generation_id="base-gen"),
        )


def test_base_document_store_reuses_validated_offsets_without_rescanning(tmp_path, monkeypatch):
    root = _make_root(tmp_path / "data-root")
    documents_path = root / "data" / "processed" / "documents.jsonl"
    offsets = {}
    offset = 0
    with documents_path.open("rb") as source:
        for line in source:
            document = json.loads(line)
            offsets[document["doc_id"]] = offset
            offset += len(line)

    import backend.search_engine.indexing.delta_index as delta_index

    def unexpected_rescan(_path):
        raise AssertionError("validated base documents were parsed a second time")

    monkeypatch.setattr(delta_index, "iter_base_documents", unexpected_rescan)
    store = delta_index.DeltaDocumentStore(
        documents_path,
        base_doc_ids=offsets,
        base_offsets=offsets,
    )
    assert store.doc_ids() == [3]
    assert store.get_many([3])[3]["title"] == "Base common"


def test_empty_term_import_document_is_kept_in_documents_and_forward_only(tmp_path):
    root = _make_root(tmp_path / "data-root")
    empty = _empty_import_document(25)
    snapshot, docs = _build(root, [empty], tmp_path / "staging" / "empty")
    doc_id = docs[0]["doc_id"]

    assert snapshot.document_store.get_many([doc_id])[doc_id]["title"] == ""
    assert snapshot.delta_forward_index.index.get_document_terms(doc_id) == []
    assert snapshot.delta_inverted_index.index.get_index() == {}
    assert snapshot.delta_barrels.entries == ()


def test_duplicate_and_conflicting_document_ids_are_rejected(tmp_path):
    root = _make_root(tmp_path / "data-root")
    parent = DeltaGenerationSnapshot.from_base(root, generation_id="base-gen")
    doc = _make_document(10, "New", "Body", ["python"])
    reservations = DynamicStateStore(root).reserve_term_ids(
        doc["title_tokens"] + doc["body_tokens"] + doc["tag_tokens"]
    )
    builder = DeltaIndexBuilder()

    with pytest.raises(ValueError, match="duplicate document ID"):
        builder.build(
            [doc, dict(doc)],
            reserved_term_ids=reservations,
            parent_generation=parent,
            generation_id="dup-batch",
            output_staging_directory=tmp_path / "staging" / "duplicate",
        )
    base_conflict = dict(doc, doc_id=3)
    with pytest.raises(ValueError, match="conflicts with existing"):
        builder.build(
            [base_conflict],
            reserved_term_ids=reservations,
            parent_generation=parent,
            generation_id="base-conflict",
            output_staging_directory=tmp_path / "staging" / "conflict",
        )


@pytest.mark.parametrize("doc_id", [0, -1, True, "4"])
def test_document_id_must_be_a_positive_integer(tmp_path, doc_id):
    root = _make_root(tmp_path / "data-root")
    parent = DeltaGenerationSnapshot.from_base(root, generation_id="base-gen")
    document = _make_document(10, "ID test", "Body", [])
    document["doc_id"] = doc_id
    with pytest.raises(ValueError, match="doc_id must be a positive integer"):
        DeltaIndexBuilder().build(
            [document],
            reserved_term_ids={},
            parent_generation=parent,
            generation_id="invalid-id",
            output_staging_directory=tmp_path / "staging" / "invalid-id",
        )


def test_missing_term_reservation_and_invalid_document_schema_fail_before_staging(tmp_path):
    root = _make_root(tmp_path / "data-root")
    parent = DeltaGenerationSnapshot.from_base(root, generation_id="base-gen")
    doc = _make_document(20, "Unreserved word", "Body", [])
    target = tmp_path / "staging" / "unreserved"
    with pytest.raises(ValueError, match="no Task 2 reservation"):
        DeltaIndexBuilder().build(
            [doc],
            reserved_term_ids={},
            parent_generation=parent,
            generation_id="unreserved",
            output_staging_directory=target,
        )
    assert not target.exists()

    malformed = dict(doc)
    malformed.pop("normalized_title")
    with pytest.raises(ValueError, match="schema mismatch"):
        DeltaIndexBuilder().build(
            [malformed],
            reserved_term_ids={},
            parent_generation=parent,
            generation_id="malformed",
            output_staging_directory=tmp_path / "staging" / "malformed",
        )


def test_delta_barrels_are_separate_even_when_numeric_bucket_matches_base(tmp_path):
    root = _make_root(tmp_path / "data-root")
    base_barrel_path = root / "indexes" / "barrels" / "barrel_00000.jsonl"
    base_record = {
        "term_id": 1,
        "df": 1,
        "postings": [{"doc_id": 3, "title_tf": 1, "body_tf": 0, "tag_tf": 0}],
    }
    base_result = BarrelStorage(base_barrel_path.parent).write_barrel(0, [base_record])
    base_bytes = base_result.path.read_bytes()
    doc = _make_document(22, "Dynamic word", "Body", ["python"])
    snapshot, docs = _build(
        root,
        [doc],
        tmp_path / "staging" / "bucket-test",
        capacity=1024,
    )
    dynamic_id = snapshot.combined_lexicon.get_term_id("dynamic")
    dynamic_path = snapshot.generation_directory / DELTA_BARREL_REL_PATH / "barrel_00000.jsonl"

    assert (dynamic_id - 1) // 1024 == 0
    assert dynamic_path.is_file()
    assert dynamic_path != base_barrel_path
    assert base_barrel_path.read_bytes() == base_bytes
    loaded = DeltaBarrelStore(
        snapshot.generation_directory,
        expected_generation_id=snapshot.generation_id,
        lexicon=snapshot.combined_lexicon,
    ).load_for_terms([dynamic_id], expected_generation_id=snapshot.generation_id)
    assert loaded[dynamic_id]["postings"][0]["doc_id"] == docs[0]["doc_id"]
    with pytest.raises(ValueError, match="another generation"):
        DeltaBarrelStore(
            snapshot.generation_directory,
            expected_generation_id="wrong-generation",
            lexicon=snapshot.combined_lexicon,
        )


def test_barrel_and_document_generation_identity_isolation(tmp_path):
    root = _make_root(tmp_path / "data-root")
    first, docs_one = _build(
        root,
        [_make_document(30, "First only", "Body", ["python"])],
        tmp_path / "staging" / "first",
        generation_id="first",
    )
    second, docs_two = _build(
        root,
        [_make_document(31, "Second only", "Body", ["python"])],
        tmp_path / "staging" / "second",
        parent=first,
        generation_id="second",
    )
    first_term = first.combined_lexicon.get_term_id("first")
    second_term = second.combined_lexicon.get_term_id("second")

    assert first.delta_barrels.load_for_terms([second_term]) == {}
    assert second.delta_barrels.load_for_terms([first_term]) == {}
    assert docs_one[0]["doc_id"] not in first.document_store.get_many([docs_two[0]["doc_id"]])


def test_duplicate_postings_and_incomplete_staging_are_rejected(tmp_path):
    root = _make_root(tmp_path / "data-root")
    doc = _make_document(40, "Repeat", "Body", [])
    snapshot, docs = _build(root, [doc], tmp_path / "staging" / "valid")
    term_id = snapshot.combined_lexicon.get_term_id("repeat")
    inverted = InvertedIndex()
    inverted.add_posting(term_id, docs[0]["doc_id"], title_tf=1)
    inverted._index[term_id].append(dict(inverted._index[term_id][0]))
    bad_inverted = DeltaInvertedIndex(snapshot.generation_id, inverted)
    with pytest.raises(ValueError):
        bad_inverted.validate_against_forward(
            snapshot.delta_forward_index, snapshot.combined_lexicon
        )

    incomplete = tmp_path / "incomplete-generation"
    shutil.copytree(snapshot.generation_directory, incomplete)
    (incomplete / DELTA_FORWARD_REL_PATH).unlink()
    with pytest.raises(ValueError, match="artifact missing or corrupt"):
        DeltaGenerationSnapshot.load(
            root,
            incomplete,
            generation_id=snapshot.generation_id,
            parent_generation=DeltaGenerationSnapshot.from_base(root, generation_id="base-gen"),
        )


def test_output_is_deterministic_across_repeated_builds(tmp_path):
    root = _make_root(tmp_path / "data-root")
    docs = [
        _make_document(70, "Order two", "Shared", ["python"]),
        _make_document(60, "Order one", "Shared", ["python"]),
    ]
    parent = DeltaGenerationSnapshot.from_base(root, generation_id="base-gen")
    ids = [10, 11]
    docs = [dict(document, doc_id=doc_id) for document, doc_id in zip(docs, ids)]
    terms = {
        token
        for document in docs
        for field in ("title_tokens", "body_tokens", "tag_tokens")
        for token in document[field]
    }
    reservations = DynamicStateStore(root).reserve_term_ids(sorted(terms))
    builder = DeltaIndexBuilder(barrel_capacity=7)
    first = builder.build(
        docs,
        reserved_term_ids=reservations,
        parent_generation=parent,
        generation_id="deterministic",
        output_staging_directory=tmp_path / "stage-a" / "generation",
    )
    second = builder.build(
        docs,
        reserved_term_ids=reservations,
        parent_generation=parent,
        generation_id="deterministic",
        output_staging_directory=tmp_path / "stage-b" / "generation",
    )
    files_a = {
        path.relative_to(first.generation_directory).as_posix(): path.read_bytes()
        for path in first.generation_directory.rglob("*")
        if path.is_file()
    }
    files_b = {
        path.relative_to(second.generation_directory).as_posix(): path.read_bytes()
        for path in second.generation_directory.rglob("*")
        if path.is_file()
    }
    assert files_a == files_b
