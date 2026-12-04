import json

import pytest

from backend.search_engine.indexing import barrels
from backend.search_engine.indexing.barrels import (
    DEFAULT_METADATA_FILENAME,
    BarrelWriteError,
    BarrelGenerator,
    BarrelMetadata,
    BarrelStorage,
    BarrelValidator,
)
from scripts import build_barrels


def write_index(path, term_ids):
    path.parent.mkdir(parents=True, exist_ok=True)
    records = [
        {
            "term_id": term_id,
            "df": 1,
            "postings": [
                {
                    "doc_id": 1,
                    "title_tf": 1,
                    "body_tf": 0,
                    "tag_tf": 0,
                }
            ],
        }
        for term_id in term_ids
    ]
    path.write_text(
        "".join(json.dumps(record) + "\n" for record in records),
        encoding="utf-8",
    )


def test_parser_defaults():
    args = build_barrels.build_parser().parse_args(["--barrel-capacity", "5"])

    assert args.root == build_barrels.REPO_ROOT
    assert args.inverted_index is None
    assert args.output_directory is None
    assert args.barrel_capacity == 5


def test_default_paths_generate_and_report_metadata(tmp_path, capsys):
    source = tmp_path / "indexes" / "inverted" / "inverted_index.jsonl"
    output = tmp_path / "indexes" / "barrels"
    write_index(source, [1, 3])

    exit_code = build_barrels.main(
        ["--root", str(tmp_path), "--barrel-capacity", "2"]
    )

    assert exit_code == 0
    metadata = BarrelMetadata.load(output / DEFAULT_METADATA_FILENAME)
    assert metadata.barrel_capacity == 2
    assert metadata.total_terms == 2
    assert metadata.barrel_count == 2

    report = capsys.readouterr().out
    assert str(source.resolve()) in report
    assert str(output.resolve()) in report
    assert "Generated barrels     : 2" in report
    assert "Total terms           : 2" in report
    assert "barrel_00000.jsonl: 1 terms" in report
    assert "barrel_00001.jsonl: 1 terms" in report
    assert str((output / DEFAULT_METADATA_FILENAME).resolve()) in report
    assert "Total elapsed" in report


def test_custom_relative_paths_and_capacity(tmp_path):
    source = tmp_path / "custom" / "input.jsonl"
    output = tmp_path / "custom-output"
    write_index(source, [2, 8])

    exit_code = build_barrels.main(
        [
            "--root",
            str(tmp_path),
            "--inverted-index",
            "custom/input.jsonl",
            "--output-directory",
            "custom-output",
            "--barrel-capacity",
            "3",
        ]
    )

    assert exit_code == 0
    metadata = BarrelMetadata.load(output / DEFAULT_METADATA_FILENAME)
    assert metadata.barrel_capacity == 3
    assert metadata.total_terms == 2
    assert [path.name for path in output.glob("barrel_*.jsonl")] == [
        "barrel_00000.jsonl",
        "barrel_00002.jsonl",
    ]


def test_missing_source_returns_nonzero(tmp_path, capsys):
    exit_code = build_barrels.main(
        ["--root", str(tmp_path), "--barrel-capacity", "10"]
    )

    assert exit_code == 1
    assert "Inverted Index file not found" in capsys.readouterr().err


def test_invalid_capacity_is_rejected_before_generation(tmp_path, capsys):
    with pytest.raises(SystemExit) as exc_info:
        build_barrels.main(
            ["--root", str(tmp_path), "--barrel-capacity", "0"]
        )

    assert exc_info.value.code == 2
    assert "--barrel-capacity must be a positive integer" in capsys.readouterr().err


def test_generation_failure_returns_nonzero(tmp_path, capsys):
    source = tmp_path / "indexes" / "inverted" / "inverted_index.jsonl"
    source.parent.mkdir(parents=True)
    source.write_text("{bad json\n", encoding="utf-8")

    exit_code = build_barrels.main(
        ["--root", str(tmp_path), "--barrel-capacity", "10"]
    )

    assert exit_code == 1
    error = capsys.readouterr().err
    assert "Barrel build failed" in error
    assert "invalid JSON" in error
    assert str(source.resolve()) in error


def test_barrel_write_error_returns_nonzero(tmp_path, monkeypatch, capsys):
    source = tmp_path / "source.jsonl"
    write_index(source, [1])

    class FailedGenerator:
        def __init__(self, source_index_path, output_directory, barrel_capacity):
            pass

        def generate(self):
            raise BarrelWriteError("simulated storage write failure")

    monkeypatch.setattr(build_barrels, "BarrelGenerator", FailedGenerator)

    exit_code = build_barrels.main(
        [
            "--root",
            str(tmp_path),
            "--inverted-index",
            str(source),
            "--barrel-capacity",
            "10",
        ]
    )

    assert exit_code == 1
    assert "simulated storage write failure" in capsys.readouterr().err


def test_filesystem_failure_returns_nonzero(tmp_path, capsys):
    source = tmp_path / "source.jsonl"
    write_index(source, [1])
    output_file = tmp_path / "not-a-directory"
    output_file.write_text("blocker", encoding="utf-8")

    exit_code = build_barrels.main(
        [
            "--root",
            str(tmp_path),
            "--inverted-index",
            str(source),
            "--output-directory",
            str(output_file),
            "--barrel-capacity",
            "10",
        ]
    )

    assert exit_code == 1
    assert "Barrel build failed" in capsys.readouterr().err


def test_keyboard_interrupt_returns_130(tmp_path, monkeypatch, capsys):
    source = tmp_path / "source.jsonl"
    write_index(source, [1])

    class InterruptingGenerator:
        def __init__(self, source_index_path, output_directory, barrel_capacity):
            pass

        def generate(self):
            raise KeyboardInterrupt

    monkeypatch.setattr(build_barrels, "BarrelGenerator", InterruptingGenerator)

    exit_code = build_barrels.main(
        [
            "--root",
            str(tmp_path),
            "--inverted-index",
            str(source),
            "--barrel-capacity",
            "10",
        ]
    )

    assert exit_code == 130
    assert "Barrel build interrupted" in capsys.readouterr().err


def test_package_exports_public_barrel_components():
    expected_exports = {
        "DEFAULT_METADATA_FILENAME",
        "FORMAT_VERSION",
        "PARTITION_STRATEGY",
        "BarrelError",
        "BarrelFileNotFoundError",
        "BarrelFormatError",
        "BarrelGenerator",
        "BarrelMetadata",
        "BarrelMetadataError",
        "BarrelStorage",
        "BarrelSummary",
        "BarrelValidationError",
        "BarrelValidator",
        "BarrelWriteError",
        "BarrelWriteResult",
        "DuplicateBarrelError",
        "InvalidBarrelCapacityError",
        "InvalidBarrelEntryError",
        "MetadataLoadError",
        "MetadataValidationError",
        "OverlappingRangeError",
    }

    assert expected_exports <= set(barrels.__all__)
    assert all(hasattr(barrels, name) for name in expected_exports)
    assert BarrelGenerator is build_barrels.BarrelGenerator
    assert BarrelMetadata is barrels.BarrelMetadata
    assert BarrelStorage is barrels.BarrelStorage
    assert BarrelValidator is barrels.BarrelValidator
