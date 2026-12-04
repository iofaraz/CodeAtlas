import json

import pytest

from backend.search_engine.indexing.barrels import BarrelGenerator
from backend.search_engine.indexing.barrels import barrel_generator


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

    assert BarrelGenerator(source, output, 10).generate() == []
    assert output.is_dir()
    assert list(output.glob("barrel_*.jsonl")) == []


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


def test_source_record_is_preserved_exactly(tmp_path):
    source = tmp_path / "inverted.jsonl"
    output = tmp_path / "barrels"
    line = (
        '{ "term_id": 5, "df": 1, "postings": '
        '[{ "doc_id": 42, "title_tf": 2, "body_tf": 3, "tag_tf": 4 }] }'
    )
    source.write_text(line + "\n", encoding="utf-8")

    BarrelGenerator(source, output, 10).generate()

    assert (output / "barrel_00000.jsonl").read_text(
        encoding="utf-8"
    ).splitlines() == [line]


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
