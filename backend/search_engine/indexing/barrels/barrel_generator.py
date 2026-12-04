"""Streaming barrel generation for the Phase 3 Inverted Index."""

from __future__ import annotations

import itertools
import json
import os
import re
import shutil
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from .barrel_metadata import BarrelMetadata, DEFAULT_METADATA_FILENAME
from .barrel_storage import BarrelStorage
from .barrel_validator import BarrelValidationError


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


class BarrelGenerator:
    _BARREL_FILENAME = re.compile(r"^barrel_\d{5,}\.jsonl$")

    def __init__(
        self,
        source_index_path: str | os.PathLike[str],
        output_directory: str | os.PathLike[str],
        barrel_capacity: int,
    ) -> None:
        self.source_index_path = Path(source_index_path)
        self.output_directory = Path(output_directory)

        if isinstance(barrel_capacity, bool) or not isinstance(barrel_capacity, int):
            raise ValueError("barrel_capacity must be a positive integer")
        if barrel_capacity <= 0:
            raise ValueError("barrel_capacity must be a positive integer")
        self.barrel_capacity = barrel_capacity

    def _iter_records(self) -> Iterator[tuple[int, int, dict[str, Any]]]:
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

                where = f"{self.source_index_path}:{line_number}"
                if not isinstance(record, dict):
                    raise ValueError(f"{where}: record must be a JSON object")
                if "term_id" not in record:
                    raise ValueError(f"{where}: missing required field 'term_id'")

                term_id = record["term_id"]
                if not _is_int(term_id) or term_id <= 0:
                    raise ValueError(
                        f"{where}: term_id must be a positive integer"
                    )
                if term_id == previous_term_id:
                    raise ValueError(
                        f"{where}: duplicate term_id {term_id}"
                    )
                if term_id < previous_term_id:
                    raise ValueError(
                        f"{where}: out-of-order term_id {term_id}; "
                        f"previous term_id was {previous_term_id}"
                    )
                previous_term_id = term_id

                yield term_id, line_number, record

    def generate(self) -> list[Path]:
        """Generate sparse barrels and metadata; return final barrel paths."""
        self.output_directory.mkdir(parents=True, exist_ok=True)
        output_paths: list[Path] = []
        staging_root = Path(
            tempfile.mkdtemp(
                prefix=".barrel-stage-",
                dir=str(self.output_directory),
            )
        )
        preserve_staging = False

        try:
            storage = BarrelStorage(staging_root)
            metadata = BarrelMetadata(self.barrel_capacity)
            staged_barrels: list[tuple[int, Path, str]] = []

            keyed_records = (
                ((term_id - 1) // self.barrel_capacity, line_number, record)
                for term_id, line_number, record in self._iter_records()
            )

            for barrel_id, group in itertools.groupby(
                keyed_records,
                key=lambda item: item[0],
            ):
                current_line_number: list[int | None] = [None]

                def iter_group_records() -> Iterator[dict[str, Any]]:
                    for _, line_number, record in group:
                        current_line_number[0] = line_number
                        yield record

                try:
                    result = storage.write_barrel(
                        barrel_id,
                        iter_group_records(),
                    )
                except BarrelValidationError as exc:
                    line_number = current_line_number[0]
                    location = (
                        f"{self.source_index_path}:{line_number}"
                        if line_number is not None
                        else str(self.source_index_path)
                    )
                    raise ValueError(
                        f"{location}: invalid source record ({exc})"
                    ) from exc

                start_term_id = barrel_id * self.barrel_capacity + 1
                end_term_id = (barrel_id + 1) * self.barrel_capacity
                metadata.add_barrel(
                    result.barrel_id,
                    start_term_id,
                    end_term_id,
                    result.term_count,
                    result.file,
                )
                staged_barrels.append(
                    (result.barrel_id, result.path, result.file)
                )

            staged_metadata_path = staging_root / DEFAULT_METADATA_FILENAME
            metadata.save(staged_metadata_path)

            backup_root = staging_root / "backups"
            backup_root.mkdir()
            backed_up_files: list[tuple[Path, Path]] = []
            promoted_files: list[Path] = []
            existing_files = sorted(
                (
                    path
                    for path in self.output_directory.iterdir()
                    if path.is_file()
                    and (
                        self._BARREL_FILENAME.match(path.name)
                        or path.name == DEFAULT_METADATA_FILENAME
                    )
                ),
                key=lambda path: path.name,
            )

            try:
                for existing_path in existing_files:
                    backup_path = backup_root / existing_path.name
                    backed_up_files.append((existing_path, backup_path))
                    os.replace(existing_path, backup_path)

                for _, staged_path, filename in sorted(
                    staged_barrels,
                    key=lambda barrel: barrel[0],
                ):
                    final_path = self.output_directory / filename
                    promoted_files.append(final_path)
                    os.replace(staged_path, final_path)
                    output_paths.append(final_path)

                final_metadata_path = (
                    self.output_directory / DEFAULT_METADATA_FILENAME
                )
                promoted_files.append(final_metadata_path)
                os.replace(staged_metadata_path, final_metadata_path)
            except BaseException as promotion_error:
                rollback_errors: list[BaseException] = []
                for promoted_path in reversed(promoted_files):
                    try:
                        if promoted_path.exists():
                            promoted_path.unlink()
                    except BaseException as exc:
                        rollback_errors.append(exc)
                for final_path, backup_path in reversed(backed_up_files):
                    try:
                        if backup_path.exists():
                            os.replace(backup_path, final_path)
                    except BaseException as exc:
                        rollback_errors.append(exc)

                if rollback_errors:
                    details = "; ".join(
                        f"{type(error).__name__}: {error}"
                        for error in rollback_errors
                    )
                    preserve_staging = True
                    diagnostic = (
                        f"rollback encountered errors: {details}; "
                        f"backups preserved at {staging_root}"
                    )
                    if hasattr(promotion_error, "add_note"):
                        promotion_error.add_note(diagnostic)
                    raise promotion_error from RuntimeError(diagnostic)
                raise
        finally:
            if not preserve_staging:
                shutil.rmtree(staging_root)

        return output_paths
