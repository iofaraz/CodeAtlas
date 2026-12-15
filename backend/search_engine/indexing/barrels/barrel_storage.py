"""Barrel storage and loading for CodeAtlas Phase 4.

Each barrel is one JSONL file (``barrel_00000.jsonl``, ``barrel_00001.jsonl``,
...). Each line is one term record in the unchanged Phase 3 Inverted Index
schema.

Design decisions
----------------
* Validation is delegated to ``BarrelValidator``; ``BarrelStorage`` exposes
  ``validate_barrel()`` as a thin wrapper so the public interface stays the
  one agreed with Faraz and Rafay.
* ``write_barrel`` streams records to a temporary file in the same directory,
  validates them as they pass through, fsyncs, and only then atomically
  replaces the final file with ``os.replace``. A failed write therefore never
  leaves a partial barrel and never damages an existing one.
* Writing an empty record stream is rejected (the generator must never ask
  for an empty barrel).
* Existing barrel files are not overwritten unless ``overwrite=True``.
"""

import json
import os
import re
import tempfile
import threading
from collections import OrderedDict
from collections import namedtuple
from pathlib import Path

from .barrel_metadata import BarrelMetadata, MetadataValidationError
from .barrel_validator import (
    BarrelError,
    BarrelFileNotFoundError,
    BarrelFormatError,
    BarrelSummary,
    BarrelValidationError,
    BarrelValidator,
    BarrelWriteError,
)

__all__ = [
    "BarrelStorage",
    "BarrelWriteResult",
    "BarrelSummary",
    "BarrelError",
    "BarrelFileNotFoundError",
    "BarrelFormatError",
    "BarrelValidationError",
    "BarrelWriteError",
]

BARREL_FILENAME_TEMPLATE = "barrel_{:05d}.jsonl"
DEFAULT_LOADED_BARREL_CACHE_SIZE = 8
_TERM_ID_PREFIX = re.compile(rb'^\s*\{\s*"term_id"\s*:\s*(\d+)\s*,')

# Returned by write_barrel so the metadata manager can record the barrel
# without re-reading the file.
BarrelWriteResult = namedtuple(
    "BarrelWriteResult",
    ["barrel_id", "path", "file", "term_count", "posting_count",
     "first_term_id", "last_term_id"],
)


class BarrelStorage:
    """Reads and writes barrel JSONL files."""

    def __init__(self, output_directory, *, loaded_barrel_cache_size=DEFAULT_LOADED_BARREL_CACHE_SIZE):
        """
        Args:
            output_directory: directory holding barrel files (str or Path).
                It is created lazily on the first write.
        """
        self.output_directory = Path(output_directory)
        self._validator = BarrelValidator()
        if (
            isinstance(loaded_barrel_cache_size, bool)
            or not isinstance(loaded_barrel_cache_size, int)
            or loaded_barrel_cache_size < 0
        ):
            raise ValueError("loaded_barrel_cache_size must be a non-negative integer")
        self._loaded_barrel_cache_size = loaded_barrel_cache_size
        self._loaded_barrel_cache = OrderedDict()
        self._loaded_barrel_cache_lock = threading.RLock()
        self._term_offset_cache = OrderedDict()

    # ------------------------------------------------------------------ #
    # Paths
    # ------------------------------------------------------------------ #
    @staticmethod
    def get_barrel_filename(barrel_id):
        """Return ``barrel_00000.jsonl``-style filename for ``barrel_id``.

        Raises:
            ValueError: if ``barrel_id`` is not a non-negative integer.
        """
        if isinstance(barrel_id, bool) or not isinstance(barrel_id, int) or barrel_id < 0:
            raise ValueError("barrel_id must be a non-negative integer, got %r" % (barrel_id,))
        return BARREL_FILENAME_TEMPLATE.format(barrel_id)

    def get_barrel_path(self, barrel_id):
        """Return the full ``Path`` of a barrel file inside the output directory."""
        return self.output_directory / self.get_barrel_filename(barrel_id)

    # ------------------------------------------------------------------ #
    # Writing
    # ------------------------------------------------------------------ #
    def write_barrel(self, barrel_id, records, overwrite=False):
        """Write one barrel from an iterable of term records.

        Records are consumed one at a time (generators are fine) and written
        immediately; the full record set is never held in memory. Each record
        is validated and ``term_id`` must be strictly increasing.

        Args:
            barrel_id: non-negative int; determines the filename.
            records: iterable of term-record dicts in ascending term_id order.
            overwrite: if False (default) an existing barrel file is never
                touched and an error is raised. If True the file is replaced
                atomically only after the new one is completely written.

        Returns:
            BarrelWriteResult with the path, filename, term/posting counts and
            first/last term_id.

        Raises:
            ValueError: invalid barrel_id.
            BarrelValidationError: invalid / duplicate / out-of-order record,
                or an empty record stream.
            BarrelWriteError: the file exists (overwrite=False) or an I/O
                error occurred.
        """
        final_path = self.get_barrel_path(barrel_id)

        if final_path.exists() and not overwrite:
            raise BarrelWriteError(
                "barrel file already exists: %s (pass overwrite=True to replace it)"
                % final_path
            )

        try:
            self.output_directory.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(
                dir=str(self.output_directory),
                prefix=final_path.name + ".",
                suffix=".tmp",
            )
        except OSError as exc:
            raise BarrelWriteError(
                "cannot prepare output for %s: %s" % (final_path, exc)
            ) from exc

        tmp_path = Path(tmp_name)
        term_count = 0
        posting_count = 0
        first_term_id = None
        last_term_id = None

        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                for record in self._validator.validate_records(records):
                    handle.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")))
                    handle.write("\n")
                    term_count += 1
                    posting_count += len(record["postings"])
                    if first_term_id is None:
                        first_term_id = record["term_id"]
                    last_term_id = record["term_id"]

                if term_count == 0:
                    raise BarrelValidationError(
                        "refusing to write empty barrel %d" % barrel_id
                    )

                handle.flush()
                os.fsync(handle.fileno())

            os.replace(str(tmp_path), str(final_path))
        except OSError as exc:
            raise BarrelWriteError("failed to write %s: %s" % (final_path, exc)) from exc
        finally:
            try:
                tmp_path.unlink()
            except OSError:
                pass  # already moved into place, or never created

        return BarrelWriteResult(
            barrel_id=barrel_id,
            path=final_path,
            file=final_path.name,
            term_count=term_count,
            posting_count=posting_count,
            first_term_id=first_term_id,
            last_term_id=last_term_id,
        )

    # ------------------------------------------------------------------ #
    # Loading
    # ------------------------------------------------------------------ #
    def iter_barrel(self, barrel_path):
        """Lazily yield validated records from one barrel file.

        The file is checked for existence immediately; parsing and validation
        happen as the returned generator is consumed, so only one record is
        held at a time. The file handle is closed when the generator is
        exhausted or closed.

        Raises:
            BarrelFileNotFoundError: (at call time) path missing / not a file.
            BarrelFormatError: bad JSON, blank line or bad encoding.
            BarrelValidationError: schema or ordering violation.
        """
        path = self._check_file_exists(barrel_path)
        return self._validator.validate_records(self._read_json_lines(path))

    def load_barrel(self, barrel_path):
        """Load and validate one barrel file independently.

        Args:
            barrel_path: path to a barrel JSONL file (str or Path).

        Returns:
            list of term-record dicts in the original Inverted Index schema,
            in ascending term_id order.

        Raises:
            BarrelFileNotFoundError, BarrelFormatError, BarrelValidationError
            (an empty file is a BarrelValidationError).
        """
        path = self._check_file_exists(barrel_path)
        stat = path.stat()
        cache_key = (str(path.resolve()), stat.st_mtime_ns, stat.st_size)
        if self._loaded_barrel_cache_size:
            with self._loaded_barrel_cache_lock:
                cached = self._loaded_barrel_cache.get(cache_key)
                if cached is not None:
                    self._loaded_barrel_cache.move_to_end(cache_key)
                    return cached

        records = list(self.iter_barrel(path))
        if not records:
            raise BarrelValidationError("barrel file is empty: %s" % path)
        if self._loaded_barrel_cache_size:
            with self._loaded_barrel_cache_lock:
                path_key = cache_key[0]
                for old_key in list(self._loaded_barrel_cache):
                    if old_key[0] == path_key:
                        del self._loaded_barrel_cache[old_key]
                self._loaded_barrel_cache[cache_key] = records
                while len(self._loaded_barrel_cache) > self._loaded_barrel_cache_size:
                    self._loaded_barrel_cache.popitem(last=False)
        return records

    def load_barrels_for_terms(self, term_ids, metadata):
        """Load each barrel containing one or more requested term IDs.

        Args:
            term_ids: iterable of positive integer term IDs.
            metadata: loaded ``BarrelMetadata`` describing the barrel files.

        Returns:
            A dict mapping each selected barrel ID to its loaded term records.
            Each selected barrel is loaded once, and records are validated by
            ``load_barrel()``.

        Raises:
            TypeError: if ``metadata`` is not a ``BarrelMetadata`` instance.
            BarrelValidationError: if ``term_ids`` is not iterable or contains
                a non-positive or non-integer value.
            MetadataValidationError: if metadata has no entry for a selected
                barrel ID.
            BarrelFileNotFoundError, BarrelFormatError, BarrelValidationError:
                if a selected barrel file is missing or invalid.
        """
        if not isinstance(metadata, BarrelMetadata):
            raise TypeError("metadata must be a loaded BarrelMetadata instance")

        try:
            term_iterator = iter(term_ids)
        except TypeError as exc:
            raise BarrelValidationError("term_ids must be an iterable") from exc

        barrel_ids = set()
        for term_id in term_iterator:
            if isinstance(term_id, bool) or not isinstance(term_id, int) or term_id <= 0:
                raise BarrelValidationError(
                    "term IDs must be positive integers, got %r" % (term_id,)
                )
            barrel_ids.add((term_id - 1) // metadata.barrel_capacity)

        selected_files = {
            barrel_id: metadata.get_barrel_file(barrel_id)
            for barrel_id in sorted(barrel_ids)
        }
        return {
            barrel_id: self.load_barrel(self.output_directory / filename)
            for barrel_id, filename in selected_files.items()
        }

    def load_records_for_term_ids(self, term_ids, metadata):
        """Read only requested term records from their sorted JSONL barrels.

        The first access to a barrel builds a compact line-offset map by
        scanning record headers. Later queries seek directly to the requested
        posting records instead of deserializing and validating every term in
        each selected barrel.
        """
        if not isinstance(metadata, BarrelMetadata):
            raise TypeError("metadata must be a loaded BarrelMetadata instance")
        try:
            term_ids = sorted(set(term_ids))
        except TypeError as error:
            raise BarrelValidationError("term_ids must be an iterable") from error
        if any(
            isinstance(term_id, bool) or not isinstance(term_id, int) or term_id <= 0
            for term_id in term_ids
        ):
            raise BarrelValidationError("term IDs must be positive integers")

        requested_by_barrel = {}
        for term_id in term_ids:
            barrel_id = (term_id - 1) // metadata.barrel_capacity
            try:
                filename = metadata.get_barrel_file(barrel_id)
            except MetadataValidationError:
                # Terms allocated after the base Lexicon may not have a base
                # barrel record; their postings are supplied by the delta.
                continue
            requested_by_barrel.setdefault(barrel_id, (filename, []))[1].append(term_id)

        selected = {}
        for barrel_id, (filename, requested) in requested_by_barrel.items():
            path = self._check_file_exists(self.output_directory / filename)
            offsets = self._offsets_for_barrel(path)
            records = []
            with path.open("rb") as source:
                for term_id in requested:
                    location = offsets.get(term_id)
                    if location is None:
                        continue
                    byte_offset, line_number = location
                    source.seek(byte_offset)
                    line = source.readline()
                    try:
                        record = json.loads(line)
                    except (UnicodeDecodeError, json.JSONDecodeError) as error:
                        raise BarrelFormatError(
                            "invalid JSON on line %d of %s" % (line_number, path)
                        ) from error
                    self._validator.validate_record(record, line_number)
                    if record["term_id"] != term_id:
                        raise BarrelValidationError(
                            "term offset index is inconsistent for term_id %d" % term_id
                        )
                    records.append(record)
            selected[barrel_id] = records
        return selected

    def _offsets_for_barrel(self, path):
        stat = path.stat()
        key = (str(path.resolve()), stat.st_mtime_ns, stat.st_size)
        with self._loaded_barrel_cache_lock:
            cached = self._term_offset_cache.get(key)
            if cached is not None:
                self._term_offset_cache.move_to_end(key)
                return cached

        offsets = {}
        previous_term_id = 0
        with path.open("rb") as source:
            line_number = 0
            byte_offset = 0
            while True:
                line = source.readline()
                if not line:
                    break
                line_number += 1
                match = _TERM_ID_PREFIX.match(line)
                if match is None:
                    try:
                        record = json.loads(line)
                        term_id = record.get("term_id") if isinstance(record, dict) else None
                    except (UnicodeDecodeError, json.JSONDecodeError) as error:
                        raise BarrelFormatError(
                            "invalid JSON on line %d of %s" % (line_number, path)
                        ) from error
                else:
                    term_id = int(match.group(1))
                if (
                    isinstance(term_id, bool)
                    or not isinstance(term_id, int)
                    or term_id <= previous_term_id
                ):
                    raise BarrelValidationError(
                        "term IDs must be positive and strictly increasing in %s" % path
                    )
                offsets[term_id] = (byte_offset, line_number)
                previous_term_id = term_id
                byte_offset += len(line)

        with self._loaded_barrel_cache_lock:
            for old_key in list(self._term_offset_cache):
                if old_key[0] == key[0]:
                    del self._term_offset_cache[old_key]
            self._term_offset_cache[key] = offsets
            while len(self._term_offset_cache) > 16:
                self._term_offset_cache.popitem(last=False)
        return offsets

    def validate_barrel(self, barrel_path):
        """Validate a barrel file by streaming it (nothing retained in memory).

        Returns:
            BarrelSummary(term_count, posting_count, first_term_id, last_term_id)

        Raises:
            Same exceptions as ``load_barrel``.
        """
        return self._validator.summarize(self.iter_barrel(barrel_path))

    # ------------------------------------------------------------------ #
    # Internals
    # ------------------------------------------------------------------ #
    @staticmethod
    def _check_file_exists(barrel_path):
        path = Path(barrel_path)
        if not path.is_file():
            raise BarrelFileNotFoundError("barrel file not found: %s" % path)
        return path

    @staticmethod
    def _read_json_lines(path):
        """Yield one decoded JSON value per line; blank lines are errors."""
        try:
            with open(str(path), "r", encoding="utf-8", newline="") as handle:
                for line_number, line in enumerate(handle, start=1):
                    text = line.rstrip("\r\n")
                    if not text.strip():
                        raise BarrelFormatError(
                            "%s line %d: blank line in JSONL file" % (path, line_number)
                        )
                    try:
                        yield json.loads(text)
                    except json.JSONDecodeError as exc:
                        raise BarrelFormatError(
                            "%s line %d: malformed JSON (%s)" % (path, line_number, exc.msg)
                        ) from exc
        except UnicodeDecodeError as exc:
            raise BarrelFormatError("%s: invalid UTF-8 (%s)" % (path, exc)) from exc
        except OSError as exc:
            raise BarrelFormatError("%s: cannot read file (%s)" % (path, exc)) from exc
