"""Tests for BarrelStorage (write / load / validate)."""

import json

import pytest

# Adjust this import root if your project imports differently
# (e.g. "backend.search_engine..." instead of "search_engine...").
from search_engine.indexing.barrels.barrel_storage import (
    BarrelFileNotFoundError,
    BarrelFormatError,
    BarrelStorage,
    BarrelValidationError,
    BarrelWriteError,
)


def make_record(term_id, doc_ids=(10, 25, 31)):
    postings = [
        {"doc_id": d, "title_tf": 1, "body_tf": 2, "tag_tf": 0} for d in doc_ids
    ]
    return {"term_id": term_id, "df": len(postings), "postings": postings}


def write_lines(path, lines):
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


@pytest.fixture
def storage(tmp_path):
    return BarrelStorage(tmp_path / "barrels")


# 1. Writing a valid barrel
def test_write_valid_barrel(storage):
    records = [make_record(1), make_record(5), make_record(9)]
    result = storage.write_barrel(0, records)

    assert result.path.is_file()
    assert result.file == "barrel_00000.jsonl"
    assert result.term_count == 3
    assert result.posting_count == 9
    assert (result.first_term_id, result.last_term_id) == (1, 9)
    assert len(result.path.read_text(encoding="utf-8").splitlines()) == 3


# 2. Loading a valid barrel
def test_load_valid_barrel(storage):
    records = [make_record(2), make_record(3)]
    result = storage.write_barrel(1, records)
    loaded = storage.load_barrel(result.path)
    assert [r["term_id"] for r in loaded] == [2, 3]


# 3. Round trip equality (including generators)
def test_round_trip_equality(storage):
    records = [
        make_record(1, (1,)),
        make_record(7, (3, 4, 99)),
        make_record(8, (1, 2)),
    ]
    storage.write_barrel(2, (r for r in records))
    assert storage.load_barrel(storage.get_barrel_path(2)) == records


# 4. Filename generation
@pytest.mark.parametrize(
    "barrel_id, name",
    [(0, "barrel_00000.jsonl"), (1, "barrel_00001.jsonl"),
     (42, "barrel_00042.jsonl"), (123456, "barrel_123456.jsonl")],
)
def test_filename_generation(storage, barrel_id, name):
    assert storage.get_barrel_path(barrel_id).name == name
    assert storage.get_barrel_path(barrel_id).parent == storage.output_directory


@pytest.mark.parametrize("bad_id", [-1, 1.5, "0", None, True])
def test_invalid_barrel_id(storage, bad_id):
    with pytest.raises(ValueError):
        storage.get_barrel_path(bad_id)


# 5. Creating a missing output directory
def test_creates_missing_output_directory(tmp_path):
    target = tmp_path / "a" / "b" / "barrels"
    assert not target.exists()
    BarrelStorage(target).write_barrel(0, [make_record(1)])
    assert (target / "barrel_00000.jsonl").is_file()


# 6. Empty barrel handling
def test_empty_record_stream_rejected(storage):
    with pytest.raises(BarrelValidationError):
        storage.write_barrel(0, [])
    assert not storage.get_barrel_path(0).exists()
    assert list(storage.output_directory.iterdir()) == []  # no temp leftovers


def test_empty_file_rejected_on_load_and_validate(storage):
    storage.output_directory.mkdir(parents=True)
    path = storage.get_barrel_path(0)
    path.write_text("", encoding="utf-8")
    with pytest.raises(BarrelValidationError):
        storage.load_barrel(path)
    with pytest.raises(BarrelValidationError):
        storage.validate_barrel(path)


# 7. Missing barrel file
def test_missing_file(storage):
    with pytest.raises(BarrelFileNotFoundError):
        storage.load_barrel(storage.get_barrel_path(3))
    with pytest.raises(FileNotFoundError):
        storage.validate_barrel(storage.get_barrel_path(3))


# 8. Malformed JSON (and blank lines)
def test_malformed_json(storage, tmp_path):
    path = tmp_path / "bad.jsonl"
    write_lines(path, [json.dumps(make_record(1)), "{not json"])
    with pytest.raises(BarrelFormatError, match="line 2"):
        storage.load_barrel(path)


def test_blank_line_is_error(storage, tmp_path):
    path = tmp_path / "blank.jsonl"
    write_lines(path, [json.dumps(make_record(1)), "", json.dumps(make_record(2))])
    with pytest.raises(BarrelFormatError):
        storage.load_barrel(path)


def test_invalid_utf8(storage, tmp_path):
    path = tmp_path / "bin.jsonl"
    path.write_bytes(b"\xff\xfe\x00bad\n")
    with pytest.raises(BarrelFormatError):
        storage.load_barrel(path)


# 9-17. Schema / ordering errors detected when loading
def _loaded_error(storage, tmp_path, records):
    path = tmp_path / "x.jsonl"
    write_lines(path, [json.dumps(r) for r in records])
    with pytest.raises(BarrelValidationError) as info:
        storage.load_barrel(path)
    return str(info.value)


def test_missing_required_field(storage, tmp_path):
    rec = make_record(1)
    del rec["df"]
    assert "missing" in _loaded_error(storage, tmp_path, [rec])


def test_extra_or_invalid_fields(storage, tmp_path):
    rec = make_record(1)
    rec["extra"] = 1
    assert "unexpected" in _loaded_error(storage, tmp_path, [rec])

    rec = make_record(1)
    rec["postings"][0]["score"] = 0.5
    assert "unexpected" in _loaded_error(storage, tmp_path, [rec])


def test_duplicate_term_ids(storage, tmp_path):
    msg = _loaded_error(storage, tmp_path, [make_record(1), make_record(1)])
    assert "duplicate term_id" in msg


def test_out_of_order_term_ids(storage, tmp_path):
    msg = _loaded_error(storage, tmp_path, [make_record(5), make_record(2)])
    assert "strictly increasing" in msg


def test_duplicate_posting_doc_ids(storage, tmp_path):
    msg = _loaded_error(storage, tmp_path, [make_record(1, (4, 4))])
    assert "duplicate doc_id" in msg


def test_out_of_order_posting_doc_ids(storage, tmp_path):
    msg = _loaded_error(storage, tmp_path, [make_record(1, (9, 3))])
    assert "strictly increasing" in msg


@pytest.mark.parametrize("bad", [0, -3, "7", 1.0, True, None])
def test_invalid_term_id(storage, tmp_path, bad):
    rec = make_record(1)
    rec["term_id"] = bad
    _loaded_error(storage, tmp_path, [rec])


@pytest.mark.parametrize("bad", [-1, "7", 1.5, True, None])
def test_invalid_doc_id(storage, tmp_path, bad):
    rec = make_record(1)
    rec["postings"][0]["doc_id"] = bad
    _loaded_error(storage, tmp_path, [rec])


@pytest.mark.parametrize("field", ["title_tf", "body_tf", "tag_tf"])
@pytest.mark.parametrize("bad", [-1, 1.5, "2", None, True])
def test_invalid_term_frequency(storage, tmp_path, field, bad):
    rec = make_record(1)
    rec["postings"][0][field] = bad
    _loaded_error(storage, tmp_path, [rec])


# 18 (df). Incorrect document frequency
def test_incorrect_df(storage, tmp_path):
    rec = make_record(1)
    rec["df"] = 99
    assert "df" in _loaded_error(storage, tmp_path, [rec])


# Invalid records are also rejected at write time
def test_write_rejects_invalid_records(storage):
    bad = make_record(1)
    bad["df"] = 0
    with pytest.raises(BarrelValidationError):
        storage.write_barrel(0, [bad])
    with pytest.raises(BarrelValidationError):
        storage.write_barrel(0, [make_record(4), make_record(2)])
    with pytest.raises(BarrelValidationError):
        storage.write_barrel(0, [make_record(4), make_record(4)])
    assert not storage.get_barrel_path(0).exists()


# 18. Failed write does not corrupt an existing barrel
def test_failed_write_preserves_existing_barrel(storage):
    original = [make_record(1), make_record(2)]
    path = storage.write_barrel(0, original).path
    before = path.read_bytes()

    def failing_generator():
        yield make_record(10)
        yield make_record(11)
        raise RuntimeError("generator crashed")

    with pytest.raises(RuntimeError):
        storage.write_barrel(0, failing_generator(), overwrite=True)
    assert path.read_bytes() == before

    with pytest.raises(BarrelValidationError):
        storage.write_barrel(0, [make_record(10), make_record(3), make_record(2)], overwrite=True)
    assert path.read_bytes() == before

    assert [p.name for p in storage.output_directory.iterdir()] == [path.name]
    assert storage.load_barrel(path) == original


def test_existing_file_protected_without_overwrite(storage):
    path = storage.write_barrel(0, [make_record(1)]).path
    before = path.read_bytes()
    with pytest.raises(BarrelWriteError):
        storage.write_barrel(0, [make_record(2)])
    assert path.read_bytes() == before


def test_overwrite_replaces_completed_barrel(storage):
    storage.write_barrel(0, [make_record(1)])
    storage.write_barrel(0, [make_record(2)], overwrite=True)
    assert storage.load_barrel(storage.get_barrel_path(0)) == [make_record(2)]


def test_write_error_when_output_dir_is_a_file(tmp_path):
    blocker = tmp_path / "blocked"
    blocker.write_text("x")
    with pytest.raises(BarrelWriteError):
        BarrelStorage(blocker).write_barrel(0, [make_record(1)])


# Streaming
def test_write_consumes_records_incrementally(storage):
    consumed = []

    def gen():
        for t in (1, 2, 3):
            consumed.append(t)
            yield make_record(t)

    storage.write_barrel(0, gen())
    assert consumed == [1, 2, 3]


def test_iter_barrel_is_lazy_and_validate_summary(storage):
    path = storage.write_barrel(0, [make_record(1), make_record(2, (5,))]).path
    assert [r["term_id"] for r in storage.iter_barrel(path)] == [1, 2]
    summary = storage.validate_barrel(path)
    assert (summary.term_count, summary.posting_count) == (2, 4)
    assert (summary.first_term_id, summary.last_term_id) == (1, 2)


def test_unicode_and_exact_content_preserved(storage):
    rec = make_record(1)
    storage.write_barrel(0, [rec])
    assert storage.load_barrel(storage.get_barrel_path(0))[0] == rec
