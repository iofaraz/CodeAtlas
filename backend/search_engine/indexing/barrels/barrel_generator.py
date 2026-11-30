"""Streaming barrel generation for the Phase 3 Inverted Index."""

from __future__ import annotations

import itertools
import json
import os
import re
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


class BarrelGenerator:
    _BARREL_FILENAME = re.compile(r"^barrel_\d{5,}\.jsonl$")

    def __init__(
        self,
        source_index_path,
        output_directory,
        barrel_capacity,
    ):
        self.source_index_path = Path(source_index_path)
        self.output_directory = Path(output_directory)

        if isinstance(barrel_capacity, bool) or not isinstance(barrel_capacity, int):
            raise ValueError("barrel_capacity must be a positive integer")
        if barrel_capacity <= 0:
            raise ValueError("barrel_capacity must be a positive integer")
        self.barrel_capacity = barrel_capacity

    def _validate_record(self, record: Any, line_number: int) -> int:
        where = f"{self.source_index_path}:{line_number}"

        if not isinstance(record, dict):
            raise ValueError(f"{where}: record must be a JSON object")

        required_fields = {"term_id", "df", "postings"}
        missing_fields = required_fields - set(record)
        if missing_fields:
            raise ValueError(
                f"{where}: missing required fields {sorted(missing_fields)}"
            )
        extra_fields = set(record) - required_fields
        if extra_fields:
            raise ValueError(f"{where}: unexpected fields {sorted(extra_fields)}")

        term_id = record["term_id"]
        if not _is_int(term_id) or term_id <= 0:
            raise ValueError(f"{where}: term_id must be a positive integer")

        df = record["df"]
        if not _is_int(df) or df <= 0:
            raise ValueError(f"{where}: df must be a positive integer")

        postings = record["postings"]
        if not isinstance(postings, list):
            raise ValueError(f"{where}: postings must be a list")
        if df != len(postings):
            raise ValueError(
                f"{where}: df {df} does not match {len(postings)} postings"
            )

        previous_doc_id = 0
        for posting in postings:
            if not isinstance(posting, dict):
                raise ValueError(f"{where}: each posting must be a JSON object")

            posting_fields = {"doc_id", "title_tf", "body_tf", "tag_tf"}
            missing_fields = posting_fields - set(posting)
            if missing_fields:
                raise ValueError(
                    f"{where}: posting missing required fields "
                    f"{sorted(missing_fields)}"
                )
            extra_fields = set(posting) - posting_fields
            if extra_fields:
                raise ValueError(
                    f"{where}: posting has unexpected fields "
                    f"{sorted(extra_fields)}"
                )

            doc_id = posting["doc_id"]
            if not _is_int(doc_id) or doc_id <= 0:
                raise ValueError(
                    f"{where}: posting doc_id must be a positive integer"
                )
            if doc_id <= previous_doc_id:
                raise ValueError(
                    f"{where}: posting doc_ids must be strictly increasing"
                )
            previous_doc_id = doc_id

            frequencies = (
                posting["title_tf"],
                posting["body_tf"],
                posting["tag_tf"],
            )
            if any(not _is_int(frequency) or frequency < 0
                   for frequency in frequencies):
                raise ValueError(
                    f"{where}: posting TF values must be non-negative integers"
                )
            if sum(frequencies) == 0:
                raise ValueError(f"{where}: posting must have a non-zero TF")

        return term_id

    def _iter_records(self) -> Iterator[tuple[int, str]]:
        if not self.source_index_path.is_file():
            raise FileNotFoundError(
                f"Inverted Index file not found: {self.source_index_path}"
            )

        previous_term_id = 0
        with self.source_index_path.open("r", encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, start=1):
                if not line.strip():
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise ValueError(
                        f"{self.source_index_path}:{line_number}: "
                        f"invalid JSON ({exc})"
                    ) from exc

                term_id = self._validate_record(record, line_number)
                if term_id == previous_term_id:
                    raise ValueError(
                        f"{self.source_index_path}:{line_number}: "
                        f"duplicate term_id {term_id}"
                    )
                if term_id < previous_term_id:
                    raise ValueError(
                        f"{self.source_index_path}:{line_number}: "
                        f"out-of-order term_id {term_id}; "
                        f"previous term_id was {previous_term_id}"
                    )
                previous_term_id = term_id

                yield term_id, line.rstrip("\r\n")

    def generate(self):
        """Generate sparse JSONL barrels and return their final paths."""
        staged_files: dict[int, Path] = {}
        promoted_files: list[tuple[Path, Path | None]] = []
        output_paths: list[Path] = []

        self.output_directory.mkdir(parents=True, exist_ok=True)

        try:
            with tempfile.TemporaryDirectory(
                prefix=".barrel-stage-",
                dir=str(self.output_directory),
            ) as staging_directory:
                staging_root = Path(staging_directory)

                keyed_records = (
                    ((term_id - 1) // self.barrel_capacity, term_id, record)
                    for term_id, record in self._iter_records()
                )

                for barrel_id, group in itertools.groupby(
                    keyed_records,
                    key=lambda item: item[0],
                ):
                    staged_path = staging_root / (
                        f"barrel_{barrel_id:05d}.jsonl"
                    )
                    with staged_path.open(
                        "w",
                        encoding="utf-8",
                        newline="\n",
                    ) as handle:
                        for _, _, record_line in group:
                            handle.write(record_line)
                            handle.write("\n")
                        handle.flush()
                        os.fsync(handle.fileno())
                    staged_files[barrel_id] = staged_path

                backup_root = staging_root / "backups"
                backup_root.mkdir()

                backed_up_files: list[tuple[Path, Path]] = []
                promoted_files = []

                try:
                    existing_barrels = [
                        path
                        for path in self.output_directory.iterdir()
                        if path.is_file()
                        and self._BARREL_FILENAME.match(path.name)
                    ]

                    for existing_path in existing_barrels:
                        backup_path = backup_root / existing_path.name
                        os.replace(existing_path, backup_path)
                        backed_up_files.append((existing_path, backup_path))

                    for barrel_id in sorted(staged_files):
                        staged_path = staged_files[barrel_id]
                        final_path = self.output_directory / (
                            f"barrel_{barrel_id:05d}.jsonl"
                        )
                        os.replace(staged_path, final_path)
                        promoted_files.append(final_path)
                        output_paths.append(final_path)
                except BaseException:
                    for promoted_path in reversed(promoted_files):
                        if promoted_path.exists():
                            promoted_path.unlink()
                    for final_path, backup_path in reversed(backed_up_files):
                        if backup_path.exists():
                            os.replace(backup_path, final_path)
                    raise

        except BaseException:
            raise

        return output_paths
