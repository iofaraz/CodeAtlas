"""Tests for BarrelMetadata (Phase 4 - Rafay)."""

import json
import os
import sys

import pytest

sys.path.insert(
    0,
    os.path.join(
        os.path.dirname(__file__),
        "..",
        "..",
        "backend",
        "search_engine",
        "indexing",
        "barrels",
    ),
)

from barrel_metadata import (  # noqa: E402
    BarrelMetadata,
    BarrelMetadataError,
    DuplicateBarrelError,
    InvalidBarrelCapacityError,
    InvalidBarrelEntryError,
    MetadataLoadError,
    MetadataValidationError,
    OverlappingRangeError,
)


def make_metadata():
    meta = BarrelMetadata(1000)
    meta.add_barrel(0, 1, 1000, 1000, "barrel_00000.jsonl")
    meta.add_barrel(1, 1001, 2000, 1000, "barrel_00001.jsonl")
    meta.add_barrel(2, 2001, 3000, 500, "barrel_00002.jsonl")
    return meta


# 1. Valid metadata creation
def test_valid_metadata_creation():
    data = make_metadata().to_dict()
    assert data["format_version"] == 1
    assert data["partition_strategy"] == "term_id_range"
    assert data["barrel_capacity"] == 1000
    assert [b["barrel_id"] for b in data["barrels"]] == [0, 1, 2]
    assert set(data["barrels"][0]) == {
        "barrel_id",
        "start_term_id",
        "end_term_id",
        "term_count",
        "file",
    }
    assert make_metadata().validate() is True


# 2. Correct total term count
def test_total_terms():
    meta = make_metadata()
    assert meta.total_terms == 2500
    assert meta.to_dict()["total_terms"] == 2500


# 3. Correct barrel count
def test_barrel_count():
    meta = make_metadata()
    assert meta.barrel_count == 3
    assert meta.to_dict()["barrel_count"] == 3


# 4. Duplicate barrel ID rejection
def test_duplicate_barrel_id_rejected():
    meta = BarrelMetadata(1000)
    meta.add_barrel(0, 1, 1000, 10, "barrel_00000.jsonl")
    with pytest.raises(DuplicateBarrelError):
        meta.add_barrel(0, 1, 1000, 10, "barrel_00001.jsonl")


# 5. Invalid barrel capacity
@pytest.mark.parametrize("capacity", [0, -5, 1.5, "1000", None, True])
def test_invalid_barrel_capacity(capacity):
    with pytest.raises(InvalidBarrelCapacityError):
        BarrelMetadata(capacity)


# 6. Invalid term-ID ranges
@pytest.mark.parametrize(
    "start,end",
    [
        (0, 10),        # start below 1
        (-3, 10),
        (500, 100),     # end before start
        (1, 1001),      # span exceeds capacity
        ("a", 10),
        (1, 10.5),
        (True, 10),
        (1, True),
        (None, 10),
    ],
)
def test_invalid_term_id_ranges(start, end):
    meta = BarrelMetadata(1000)
    with pytest.raises(InvalidBarrelEntryError):
        meta.add_barrel(0, start, end, 1, "barrel_00000.jsonl")


@pytest.mark.parametrize(
    "barrel_id,start,end",
    [
        (1, 10, 20),
        (1, 11, 19),
    ],
)
def test_incorrect_assigned_ranges_rejected(barrel_id, start, end):
    meta = BarrelMetadata(10)
    with pytest.raises(InvalidBarrelEntryError, match="assigned range"):
        meta.add_barrel(barrel_id, start, end, 1, "barrel_00001.jsonl")


def test_overlapping_range_rejected_by_assigned_range_validation():
    meta = BarrelMetadata(10)
    meta.add_barrel(0, 1, 10, 1, "barrel_00000.jsonl")

    with pytest.raises(InvalidBarrelEntryError, match="assigned range"):
        meta.add_barrel(1, 10, 19, 1, "barrel_00001.jsonl")


def test_correct_assigned_ranges():
    meta = BarrelMetadata(10)
    meta.add_barrel(0, 1, 10, 1, "barrel_00000.jsonl")
    meta.add_barrel(1, 11, 20, 2, "barrel_00001.jsonl")
    meta.add_barrel(9, 91, 100, 1, "barrel_00009.jsonl")

    assert [
        (entry["barrel_id"], entry["start_term_id"], entry["end_term_id"])
        for entry in meta.to_dict()["barrels"]
    ] == [(0, 1, 10), (1, 11, 20), (9, 91, 100)]
    assert meta.validate() is True


@pytest.mark.parametrize("barrel_id", [-1, True, 1.5, "1"])
def test_invalid_barrel_id(barrel_id):
    meta = BarrelMetadata(10)
    with pytest.raises(InvalidBarrelEntryError):
        meta.add_barrel(barrel_id, 1, 10, 1, "barrel_00000.jsonl")


# 8. Incorrect total term count
def test_incorrect_total_terms_rejected_on_load():
    data = make_metadata().to_dict()
    data["total_terms"] = 9999
    with pytest.raises(MetadataValidationError):
        BarrelMetadata.from_dict(data)


# 9. Incorrect barrel count
def test_incorrect_barrel_count_rejected_on_load():
    data = make_metadata().to_dict()
    data["barrel_count"] = 7
    with pytest.raises(MetadataValidationError):
        BarrelMetadata.from_dict(data)


def make_single_barrel_dict():
    meta = BarrelMetadata(10)
    meta.add_barrel(0, 1, 10, 1, "barrel_00000.jsonl")
    return meta.to_dict()


def test_boolean_total_terms_rejected_on_load():
    data = make_single_barrel_dict()
    data["total_terms"] = True
    with pytest.raises(MetadataValidationError, match="total_terms"):
        BarrelMetadata.from_dict(data)


def test_boolean_barrel_count_rejected_on_load():
    data = make_single_barrel_dict()
    data["barrel_count"] = True
    with pytest.raises(MetadataValidationError, match="barrel_count"):
        BarrelMetadata.from_dict(data)


@pytest.mark.parametrize("field", ["total_terms", "barrel_count"])
@pytest.mark.parametrize("value", [-1, 1.0, "1"])
def test_invalid_declared_counts_rejected_on_load(field, value):
    data = make_single_barrel_dict()
    data[field] = value
    with pytest.raises(MetadataValidationError, match=field):
        BarrelMetadata.from_dict(data)


# 10. Empty barrel rejection
@pytest.mark.parametrize("count", [0, -1, True])
def test_empty_barrel_rejected(count):
    meta = BarrelMetadata(1000)
    with pytest.raises(InvalidBarrelEntryError):
        meta.add_barrel(0, 1, 1000, count, "barrel_00000.jsonl")


# 11. Invalid file paths
@pytest.mark.parametrize(
    "path",
    [
        "",
        "   ",
        None,
        123,
        "/abs/barrel_00000.jsonl",
        "C:\\data\\barrel_00000.jsonl",
        "../barrel_00000.jsonl",
        "a/../../b.jsonl",
        "dir/",
    ],
)
def test_invalid_file_paths(path):
    meta = BarrelMetadata(1000)
    with pytest.raises(InvalidBarrelEntryError):
        meta.add_barrel(0, 1, 1000, 5, path)


def test_duplicate_file_rejected():
    meta = BarrelMetadata(1000)
    meta.add_barrel(0, 1, 1000, 5, "barrel_00000.jsonl")
    with pytest.raises(DuplicateBarrelError):
        meta.add_barrel(1, 1001, 2000, 5, "barrel_00000.jsonl")


# 12. Save and load round-trip equality
def test_save_load_round_trip(tmp_path):
    meta = make_metadata()
    path = tmp_path / "nested" / "barrel_metadata.json"
    meta.save(path)
    loaded = BarrelMetadata.load(path)
    assert loaded == meta
    assert loaded.to_dict() == meta.to_dict()
    assert not [p for p in path.parent.iterdir() if p.suffix == ".tmp"]


def test_saved_file_matches_schema(tmp_path):
    path = tmp_path / "m.json"
    make_metadata().save(path)
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["barrel_count"] == len(raw["barrels"]) == 3


# 13. Missing metadata file
def test_missing_metadata_file(tmp_path):
    with pytest.raises(MetadataLoadError):
        BarrelMetadata.load(tmp_path / "does_not_exist.json")


# 14. Malformed JSON
def test_malformed_json(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text("{not valid json", encoding="utf-8")
    with pytest.raises(MetadataLoadError):
        BarrelMetadata.load(path)


# 15. Sparse term-ID ranges
def test_sparse_term_id_ranges(tmp_path):
    meta = BarrelMetadata(1000)
    # Assigned interval 1001-2000, but only 2 terms actually present.
    meta.add_barrel(1, 1001, 2000, 2, "barrel_00001.jsonl")
    # Gaps: barrels 0 and 2 are empty and are not listed.
    meta.add_barrel(3, 3001, 4000, 3, "barrel_00003.jsonl")
    data = meta.to_dict()
    assert [entry["barrel_id"] for entry in data["barrels"]] == [1, 3]
    assert (
        data["barrels"][0]["start_term_id"],
        data["barrels"][0]["end_term_id"],
    ) == (1001, 2000)
    assert (
        data["barrels"][1]["start_term_id"],
        data["barrels"][1]["end_term_id"],
    ) == (3001, 4000)
    assert meta.total_terms == 5

    path = tmp_path / "sparse.json"
    meta.save(path)
    assert BarrelMetadata.load(path) == meta


def test_empty_metadata_is_valid():
    meta = BarrelMetadata(10)

    assert meta.validate() is True
    assert meta.total_terms == 0
    assert meta.barrel_count == 0
    assert meta.to_dict()["barrels"] == []
    assert BarrelMetadata.from_dict(meta.to_dict()) == meta


# Extra: header/schema checks on load
def test_load_rejects_wrong_strategy_and_version():
    data = make_metadata().to_dict()
    bad = dict(data, partition_strategy="hash")
    with pytest.raises(MetadataValidationError):
        BarrelMetadata.from_dict(bad)
    bad = dict(data, format_version=99)
    with pytest.raises(MetadataValidationError):
        BarrelMetadata.from_dict(bad)


def test_load_rejects_missing_fields():
    data = make_metadata().to_dict()
    del data["barrels"]
    with pytest.raises(MetadataValidationError):
        BarrelMetadata.from_dict(data)


def test_all_errors_share_base_class():
    for exc in (
        DuplicateBarrelError,
        InvalidBarrelCapacityError,
        InvalidBarrelEntryError,
        MetadataLoadError,
        MetadataValidationError,
        OverlappingRangeError,
    ):
        assert issubclass(exc, BarrelMetadataError)