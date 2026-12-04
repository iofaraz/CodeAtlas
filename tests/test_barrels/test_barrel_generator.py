import json

import pytest

from backend.search_engine.indexing.barrels import BarrelGenerator
from backend.search_engine.indexing.barrels import barrel_generator
from backend.search_engine.indexing.barrels.barrel_metadata import (
    DEFAULT_METADATA_FILENAME,
    BarrelMetadata,
)
from backend.search_engine.indexing.barrels.barrel_storage import BarrelStorage
from backend.search_engine.indexing.barrels.barrel_validator import (
    BarrelValidationError,
)


def test_package_level_import():
    from backend.search_engine.indexing.barrels import BarrelGenerator as Exported

    assert Exported is BarrelGenerator


def write_index(path, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        line if isinstance(line, str)
        else json.dumps(line, separators=(",", ":"))
        for line in records
    ]
    path.write_text("\n".join(line.rstrip("\r\n") for line in lines) + "\n",
                    encoding="utf-8")


def record(term_id, doc_id=1, title_tf=1, body_tf=0, tag_tf=0, df=None):
    return {
        "term_id": term_id,
        "df": df if df is not None else 1,
        "postings": [
            {
                "doc_id": doc_id,
                "title_tf": title_tf,
                "body_tf": body_tf,
                "tag_tf": tag_tf,
            }
        ],
    }


@pytest.mark.parametrize(
    "capacity",
    [0, -1, -100],
)
def test_rejects_non_positive_capacity(tmp_path, capacity):
    with pytest.raises(ValueError, match="positive integer"):
        BarrelGenerator(tmp_path / "source.jsonl", tmp_path / "barrels", capacity)


@pytest.mark.parametrize("capacity", [True, False, 1.5, "10", None])
def test_rejects_invalid_capacity_types(tmp_path, capacity):
    with pytest.raises(ValueError, match="positive integer"):
        BarrelGenerator(tmp_path / "source.jsonl", tmp_path / "barrels", capacity)


def test_range_boundary_barrel_ids(tmp_path):
    source = tmp_path / "inverted.jsonl"
    output = tmp_path / "barrels"
    write_index(
        source,
        [json.dumps(record(1)) + "\n",
         json.dumps(record(10)) + "\n",
         json.dumps(record(11)) + "\n"],
    )

    paths = BarrelGenerator(source, output, 10).generate()

    assert [path.name for path in paths] == [
        "barrel_00000.jsonl",
        "barrel_00001.jsonl",
    ]


def test_multiple_barrels_preserve_sorted_records(tmp_path):
    source = tmp_path / "inverted.jsonl"
    output = tmp_path / "barrels"
    write_index(
        source,
        [json.dumps(record(term_id)) + "\n" for term_id in range(1, 8)],
    )

    BarrelGenerator(source, output, 3).generate()

    assert [json.loads(line)["term_id"] for line in
            (output / "barrel_00000.jsonl").read_text().splitlines()] == [1, 2, 3]
    assert [json.loads(line)["term_id"] for line in
            (output / "barrel_00001.jsonl").read_text().splitlines()] == [4, 5, 6]
    assert [json.loads(line)["term_id"] for line in
            (output / "barrel_00002.jsonl").read_text().splitlines()] == [7]


def test_sparse_ranges_create_only_used_barrels(tmp_path):
    source = tmp_path / "inverted.jsonl"
    output = tmp_path / "barrels"
    write_index(
        source,
        [json.dumps(record(1)) + "\n",
         json.dumps(record(21)) + "\n"],
    )

    paths = BarrelGenerator(source, output, 10).generate()

    assert [path.name for path in paths] == [
        "barrel_00000.jsonl",
        "barrel_00002.jsonl",
    ]
    assert not (output / "barrel_00001.jsonl").exists()


def test_single_barrel(tmp_path):
    source = tmp_path / "inverted.jsonl"
    output = tmp_path / "barrels"
    write_index(source, [json.dumps(record(1)) + "\n",
                         json.dumps(record(2)) + "\n"])

    paths = BarrelGenerator(source, output, 100).generate()

    assert [path.name for path in paths] == ["barrel_00000.jsonl"]


def test_empty_source_creates_no_barrels(tmp_path):
    source = tmp_path / "inverted.jsonl"
    source.write_text("", encoding="utf-8")
    output = tmp_path / "barrels"
    output.mkdir()

    stale_barrel = output / "barrel_00000.jsonl"
    stale_barrel.write_text("stale\n", encoding="utf-8")
    stale_metadata = BarrelMetadata(10)
    stale_metadata.add_barrel(0, 1, 10, 1, "barrel_00000.jsonl")
    stale_metadata.save(output / DEFAULT_METADATA_FILENAME)
    unrelated = output / "notes.txt"
    unrelated.write_text("preserve me", encoding="utf-8")

    assert BarrelGenerator(source, output, 10).generate() == []
    assert output.is_dir()
    assert list(output.glob("barrel_*.jsonl")) == []
    empty_metadata = BarrelMetadata.load(output / DEFAULT_METADATA_FILENAME)
    assert empty_metadata.total_terms == 0
    assert empty_metadata.barrel_count == 0
    assert empty_metadata.barrel_capacity == 10
    assert not stale_barrel.exists()
    assert unrelated.read_text(encoding="utf-8") == "preserve me"


def test_duplicate_term_ids_are_rejected(tmp_path):
    source = tmp_path / "inverted.jsonl"
    write_index(source, [json.dumps(record(3)) + "\n",
                         json.dumps(record(3)) + "\n"])

    with pytest.raises(ValueError, match=r"inverted\.jsonl:2: duplicate term_id 3"):
        BarrelGenerator(source, tmp_path / "barrels", 10).generate()


def test_out_of_order_term_ids_are_rejected(tmp_path):
    source = tmp_path / "inverted.jsonl"
    write_index(source, [json.dumps(record(4)) + "\n",
                         json.dumps(record(2)) + "\n"])

    with pytest.raises(ValueError, match=r"inverted\.jsonl:2: out-of-order term_id 2"):
        BarrelGenerator(source, tmp_path / "barrels", 10).generate()


def test_invalid_json_includes_source_line(tmp_path):
    source = tmp_path / "inverted.jsonl"
    source.write_text("{not json}\n", encoding="utf-8")

    with pytest.raises(ValueError, match=r"inverted\.jsonl:1: invalid JSON"):
        BarrelGenerator(source, tmp_path / "barrels", 10).generate()


@pytest.mark.parametrize(
    "bad_record",
    [
        [],
        {"term_id": 1, "df": 1},
        record(0),
        record(1, df=2),
        {"term_id": 1, "df": 1, "postings": []},
        {"term_id": 1, "df": 1, "postings": [{
            "doc_id": 1, "title_tf": True, "body_tf": 0, "tag_tf": 0
        }]},
    ],
)
def test_malformed_records_are_rejected(tmp_path, bad_record):
    source = tmp_path / "inverted.jsonl"
    source.write_text(json.dumps(bad_record) + "\n", encoding="utf-8")

    with pytest.raises(ValueError, match=r"inverted\.jsonl:1:"):
        BarrelGenerator(source, tmp_path / "barrels", 10).generate()


def test_source_record_round_trips_semantically(tmp_path):
    source = tmp_path / "inverted.jsonl"
    output = tmp_path / "barrels"
    line = (
        '{ "term_id": 5, "df": 1, "postings": '
        '[{ "doc_id": 42, "title_tf": 2, "body_tf": 3, "tag_tf": 4 }] }'
    )
    source.write_text(line + "\n", encoding="utf-8")

    paths = BarrelGenerator(source, output, 10).generate()

    original_record = json.loads(line)
    generated_record = json.loads(paths[0].read_text(encoding="utf-8"))
    assert generated_record == original_record


def test_missing_source_is_file_error(tmp_path):
    with pytest.raises(FileNotFoundError, match="Inverted Index file not found"):
        BarrelGenerator(
            tmp_path / "missing.jsonl",
            tmp_path / "barrels",
            10,
        ).generate()


def test_failed_generation_leaves_no_final_barrel_files(tmp_path):
    source = tmp_path / "inverted.jsonl"
    output = tmp_path / "barrels"
    write_index(
        source,
        [json.dumps(record(1)) + "\n",
         "{bad json\n"],
    )

    with pytest.raises(ValueError, match="invalid JSON"):
        BarrelGenerator(source, output, 10).generate()

    assert not list(output.glob("barrel_*.jsonl"))


def test_five_digit_filename_convention(tmp_path):
    source = tmp_path / "inverted.jsonl"
    output = tmp_path / "barrels"
    write_index(source, [json.dumps(record(term_id)) + "\n"
                         for term_id in range(1, 12)])

    paths = BarrelGenerator(source, output, 1).generate()

    assert [path.name for path in paths] == [
        f"barrel_{barrel_id:05d}.jsonl"
        for barrel_id in range(11)
    ]


def test_successful_regeneration_removes_obsolete_barrels(tmp_path):
    source = tmp_path / "inverted.jsonl"
    output = tmp_path / "barrels"
    output.mkdir()
    for barrel_id in (0, 1, 2, 3):
        (output / f"barrel_{barrel_id:05d}.jsonl").write_text(
            "stale\n", encoding="utf-8"
        )

    write_index(source, [json.dumps(record(1)) + "\n",
                         json.dumps(record(2)) + "\n"])

    paths = BarrelGenerator(source, output, 10).generate()

    assert [path.name for path in paths] == ["barrel_00000.jsonl"]
    assert sorted(path.name for path in output.glob("barrel_*.jsonl")) == [
        "barrel_00000.jsonl"
    ]


def test_successful_regeneration_removes_stale_large_barrel_ids(tmp_path):
    source = tmp_path / "inverted.jsonl"
    output = tmp_path / "barrels"
    output.mkdir()
    stale_99999 = output / "barrel_99999.jsonl"
    stale_100000 = output / "barrel_100000.jsonl"
    stale_99999.write_text("stale 99999\n", encoding="utf-8")
    stale_100000.write_text("stale 100000\n", encoding="utf-8")

    write_index(source, [json.dumps(record(1)) + "\n"])

    paths = BarrelGenerator(source, output, 10).generate()

    assert [path.name for path in paths] == ["barrel_00000.jsonl"]
    assert sorted(path.name for path in output.glob("barrel_*.jsonl")) == [
        "barrel_00000.jsonl"
    ]
    assert not stale_99999.exists()
    assert not stale_100000.exists()


def test_metadata_and_storage_integrate_with_sparse_assigned_ranges(tmp_path):
    source = tmp_path / "inverted.jsonl"
    output = tmp_path / "barrels"
    write_index(source, [record(2), record(22)])

    paths = BarrelGenerator(source, output, 10).generate()
    metadata = BarrelMetadata.load(output / DEFAULT_METADATA_FILENAME)
    entries = metadata.to_dict()["barrels"]

    assert metadata.barrel_capacity == 10
    assert metadata.total_terms == 2
    assert metadata.barrel_count == 2
    assert [path.name for path in paths] == [
        "barrel_00000.jsonl",
        "barrel_00002.jsonl",
    ]
    assert [
        (entry["barrel_id"], entry["start_term_id"], entry["end_term_id"])
        for entry in entries
    ] == [(0, 1, 10), (2, 21, 30)]
    assert [entry["file"] for entry in entries] == [path.name for path in paths]

    storage = BarrelStorage(output)
    for path, entry in zip(paths, entries):
        barrel_records = storage.load_barrel(path)
        assert len(barrel_records) == entry["term_count"]
        assert all(
            entry["start_term_id"] <= item["term_id"] <= entry["end_term_id"]
            for item in barrel_records
        )


def test_successful_regeneration_replaces_metadata(tmp_path):
    source = tmp_path / "inverted.jsonl"
    output = tmp_path / "barrels"
    write_index(source, [record(1), record(11)])
    BarrelGenerator(source, output, 10).generate()
    metadata_path = output / DEFAULT_METADATA_FILENAME
    previous_metadata = metadata_path.read_bytes()

    write_index(source, [record(1)])
    paths = BarrelGenerator(source, output, 10).generate()

    metadata = BarrelMetadata.load(metadata_path)
    assert [path.name for path in paths] == ["barrel_00000.jsonl"]
    assert metadata.total_terms == 1
    assert metadata.barrel_count == 1
    assert metadata_path.read_bytes() != previous_metadata
    assert not (output / "barrel_00001.jsonl").exists()


def test_failed_regeneration_preserves_existing_files(tmp_path):
    source = tmp_path / "inverted.jsonl"
    output = tmp_path / "barrels"
    output.mkdir()
    existing = output / "barrel_00000.jsonl"
    existing.write_text("existing barrel\n", encoding="utf-8")
    source.write_text("{bad json\n", encoding="utf-8")

    with pytest.raises(ValueError, match="invalid JSON"):
        BarrelGenerator(source, output, 10).generate()

    assert existing.read_text(encoding="utf-8") == "existing barrel\n"


def test_promotion_failure_rolls_back_promoted_and_existing_files(
    tmp_path,
    monkeypatch,
):
    source = tmp_path / "inverted.jsonl"
    output = tmp_path / "barrels"
    output.mkdir()
    existing_0 = output / "barrel_00000.jsonl"
    existing_1 = output / "barrel_00001.jsonl"
    existing_0.write_text("existing zero\n", encoding="utf-8")
    existing_1.write_text("existing one\n", encoding="utf-8")
    write_index(
        source,
        [json.dumps(record(1)) + "\n",
         json.dumps(record(11)) + "\n"],
    )

    original_replace = barrel_generator.os.replace
    promoted_stage_replacements = [0]

    def failing_replace(src, dst):
        src_path = barrel_generator.Path(src)
        dst_path = barrel_generator.Path(dst)
        if (
            ".barrel-stage-" in str(src_path)
            and dst_path.parent == output
        ):
            promoted_stage_replacements[0] += 1
            if promoted_stage_replacements[0] == 2:
                raise OSError("simulated promotion failure")
        return original_replace(src, dst)

    monkeypatch.setattr(barrel_generator.os, "replace", failing_replace)

    with pytest.raises(OSError, match="simulated promotion failure"):
        BarrelGenerator(source, output, 10).generate()

    assert existing_0.read_text(encoding="utf-8") == "existing zero\n"
    assert existing_1.read_text(encoding="utf-8") == "existing one\n"
    assert sorted(path.name for path in output.glob("barrel_*.jsonl")) == [
        "barrel_00000.jsonl",
        "barrel_00001.jsonl",
    ]
    assert list(output.glob(".barrel-stage-*")) == []


@pytest.mark.parametrize(
    "restore_error_type,restore_error_message",
    [
        (OSError, "simulated barrel restore failure"),
        (KeyboardInterrupt, "simulated barrel restore interruption"),
    ],
    ids=["os-error", "keyboard-interrupt"],
)
def test_rollback_failure_preserves_backup_directory(
    tmp_path,
    monkeypatch,
    restore_error_type,
    restore_error_message,
):
    source = tmp_path / "inverted.jsonl"
    output = tmp_path / "barrels"
    write_index(source, [record(1), record(11)])
    BarrelGenerator(source, output, 10).generate()

    original_barrel_0 = (output / "barrel_00000.jsonl").read_bytes()
    original_barrel_1 = (output / "barrel_00001.jsonl").read_bytes()
    metadata_path = output / DEFAULT_METADATA_FILENAME
    original_metadata = metadata_path.read_bytes()
    write_index(source, [record(2), record(22)])

    original_replace = barrel_generator.os.replace
    metadata_promotion_failed = [False]
    barrel_restore_failed = [False]

    def failing_replace(src, dst):
        src_path = barrel_generator.Path(src)
        dst_path = barrel_generator.Path(dst)
        if (
            dst_path == metadata_path
            and src_path.name == DEFAULT_METADATA_FILENAME
            and src_path.parent != output
            and not metadata_promotion_failed[0]
        ):
            metadata_promotion_failed[0] = True
            raise OSError("simulated metadata promotion failure")
        if (
            src_path.parent.name == "backups"
            and src_path.name == "barrel_00001.jsonl"
            and not barrel_restore_failed[0]
        ):
            barrel_restore_failed[0] = True
            raise restore_error_type(restore_error_message)
        return original_replace(src, dst)

    monkeypatch.setattr(barrel_generator.os, "replace", failing_replace)

    with pytest.raises(OSError, match="simulated metadata promotion failure") as exc_info:
        BarrelGenerator(source, output, 10).generate()

    assert type(exc_info.value) is OSError
    assert str(exc_info.value) == "simulated metadata promotion failure"
    assert metadata_promotion_failed[0]
    assert barrel_restore_failed[0]

    diagnostic = str(exc_info.value.__cause__)
    staging_directories = list(output.glob(".barrel-stage-*"))
    assert len(staging_directories) == 1
    staging_directory = staging_directories[0]
    assert str(staging_directory) in diagnostic
    assert restore_error_message in diagnostic
    assert (staging_directory / "backups" / "barrel_00001.jsonl").read_bytes() == (
        original_barrel_1
    )

    assert (output / "barrel_00000.jsonl").read_bytes() == original_barrel_0
    assert metadata_path.read_bytes() == original_metadata


def test_metadata_write_failure_preserves_previous_generation(
    tmp_path,
    monkeypatch,
):
    source = tmp_path / "inverted.jsonl"
    output = tmp_path / "barrels"
    write_index(source, [record(1), record(11)])
    BarrelGenerator(source, output, 10).generate()
    previous_files = {
        path.name: path.read_bytes()
        for path in output.iterdir()
        if path.is_file()
    }

    write_index(source, [record(2), record(22)])

    def fail_metadata_save(self, output_path):
        raise OSError("simulated metadata write failure")

    monkeypatch.setattr(BarrelMetadata, "save", fail_metadata_save)

    with pytest.raises(OSError, match="simulated metadata write failure"):
        BarrelGenerator(source, output, 10).generate()

    assert {
        path.name: path.read_bytes()
        for path in output.iterdir()
        if path.is_file()
    } == previous_files


def test_metadata_promotion_failure_rolls_back_barrels_and_metadata(
    tmp_path,
    monkeypatch,
):
    source = tmp_path / "inverted.jsonl"
    output = tmp_path / "barrels"
    write_index(source, [record(1), record(11)])
    BarrelGenerator(source, output, 10).generate()
    stale_large_barrel = output / "barrel_100000.jsonl"
    stale_large_barrel.write_text("stale high ID\n", encoding="utf-8")
    previous_files = {
        path.name: path.read_bytes()
        for path in output.iterdir()
        if path.is_file()
    }

    write_index(source, [record(2), record(22)])
    metadata_path = output / DEFAULT_METADATA_FILENAME
    original_replace = barrel_generator.os.replace
    failed_metadata_promotion = [False]

    def fail_metadata_promotion(src, dst):
        src_path = barrel_generator.Path(src)
        dst_path = barrel_generator.Path(dst)
        if (
            dst_path == metadata_path
            and src_path.name == DEFAULT_METADATA_FILENAME
            and src_path.parent != output
            and not failed_metadata_promotion[0]
        ):
            failed_metadata_promotion[0] = True
            raise OSError("simulated metadata promotion failure")
        return original_replace(src, dst)

    monkeypatch.setattr(barrel_generator.os, "replace", fail_metadata_promotion)

    with pytest.raises(OSError, match="simulated metadata promotion failure"):
        BarrelGenerator(source, output, 10).generate()

    assert failed_metadata_promotion[0]
    assert {
        path.name: path.read_bytes()
        for path in output.iterdir()
        if path.is_file()
    } == previous_files


def test_processing_is_incremental(tmp_path, monkeypatch):
    source = tmp_path / "inverted.jsonl"
    write_index(
        source,
        [json.dumps(record(term_id)) + "\n" for term_id in range(1, 101)],
    )
    generator = BarrelGenerator(source, tmp_path / "barrels", 10)

    consumed = [0]
    original_iter_records = generator._iter_records

    def tracking_iterator():
        for item in original_iter_records():
            consumed[0] += 1
            yield item

    monkeypatch.setattr(generator, "_iter_records", tracking_iterator)

    paths = generator.generate()

    assert len(paths) == 10
    assert consumed[0] == 100


def test_generator_passes_iterators_to_storage(tmp_path, monkeypatch):
    source = tmp_path / "inverted.jsonl"
    write_index(source, [record(1), record(2), record(11)])
    original_write_barrel = BarrelStorage.write_barrel
    received_barrel_ids = []

    def check_iterator(self, barrel_id, records, overwrite=False):
        assert not isinstance(records, list)
        assert iter(records) is records
        received_barrel_ids.append(barrel_id)
        return original_write_barrel(self, barrel_id, records, overwrite)

    monkeypatch.setattr(BarrelStorage, "write_barrel", check_iterator)

    paths = BarrelGenerator(source, tmp_path / "barrels", 10).generate()

    assert [path.name for path in paths] == [
        "barrel_00000.jsonl",
        "barrel_00001.jsonl",
    ]
    assert received_barrel_ids == [0, 1]


def test_storage_validation_error_includes_source_line_and_cause(tmp_path):
    source = tmp_path / "inverted.jsonl"
    valid = json.dumps(record(1))
    invalid = json.dumps(record(2, title_tf=True))
    source.write_text(f"{valid}\n{invalid}\n", encoding="utf-8")

    with pytest.raises(
        ValueError,
        match=r"inverted\.jsonl:2: invalid source record",
    ) as exc_info:
        BarrelGenerator(source, tmp_path / "barrels", 10).generate()

    assert isinstance(exc_info.value.__cause__, BarrelValidationError)
