"""Barrel metadata management for CodeAtlas.
"""

import json
import os
import tempfile
from pathlib import PurePosixPath, PureWindowsPath

FORMAT_VERSION = 1
PARTITION_STRATEGY = "term_id_range"
DEFAULT_METADATA_FILENAME = "barrel_metadata.json"


class BarrelMetadataError(ValueError):
    """Base class for all barrel metadata errors."""


class InvalidBarrelCapacityError(BarrelMetadataError):
    """barrel_capacity is not a positive integer."""


class InvalidBarrelEntryError(BarrelMetadataError):
    """A single barrel entry is invalid (id, range, count or file)."""


class DuplicateBarrelError(InvalidBarrelEntryError):
    """A barrel ID (or file) is already present."""


class OverlappingRangeError(InvalidBarrelEntryError):
    """Two barrels have overlapping term-ID ranges."""


class MetadataValidationError(BarrelMetadataError):
    """Metadata as a whole is inconsistent (totals, counts, header)."""


class MetadataLoadError(BarrelMetadataError):
    """The metadata file is missing, unreadable or malformed."""


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _check_capacity(capacity):
    if not _is_int(capacity) or capacity <= 0:
        raise InvalidBarrelCapacityError(
            f"barrel_capacity must be a positive integer, got {capacity!r}"
        )


def _check_relative_file(file):
    if not isinstance(file, str) or not file.strip():
        raise InvalidBarrelEntryError(f"file must be a non-empty string, got {file!r}")
    if "\x00" in file:
        raise InvalidBarrelEntryError("file path must not contain NUL characters")
    normalized = file.replace("\\", "/")
    if (
        PurePosixPath(normalized).is_absolute()
        or PureWindowsPath(file).is_absolute()
        or PureWindowsPath(file).drive
    ):
        raise InvalidBarrelEntryError(f"file path must be relative, got {file!r}")
    parts = PurePosixPath(normalized).parts
    if not parts or ".." in parts:
        raise InvalidBarrelEntryError(
            f"file path must be relative and must not contain '..': {file!r}"
        )
    if normalized.endswith("/"):
        raise InvalidBarrelEntryError(f"file path must name a file, got {file!r}")


class BarrelMetadata:
    """Compact, validated description of generated barrels."""

    def __init__(self, barrel_capacity):
        _check_capacity(barrel_capacity)
        self.barrel_capacity = barrel_capacity
        # barrel_id -> (start_term_id, end_term_id, term_count, file)
        self._barrels = {}

    # ------------------------------------------------------------------ build
    @property
    def total_terms(self):
        return sum(entry[2] for entry in self._barrels.values())

    @property
    def barrel_count(self):
        return len(self._barrels)

    def add_barrel(self, barrel_id, start_term_id, end_term_id, term_count, file):
        """Register one generated, non-empty barrel."""
        self._validate_entry(barrel_id, start_term_id, end_term_id, term_count, file)

        if barrel_id in self._barrels:
            raise DuplicateBarrelError(f"duplicate barrel_id {barrel_id}")
        for other_id, (o_start, o_end, _count, o_file) in self._barrels.items():
            if start_term_id <= o_end and o_start <= end_term_id:
                raise OverlappingRangeError(
                    f"barrel {barrel_id} range {start_term_id}-{end_term_id} overlaps "
                    f"barrel {other_id} range {o_start}-{o_end}"
                )
            if file == o_file:
                raise DuplicateBarrelError(
                    f"file {file!r} already used by barrel {other_id}"
                )

        self._barrels[barrel_id] = (start_term_id, end_term_id, term_count, file)

    def get_barrel_file(self, barrel_id):
        """Return the registered filename for ``barrel_id``.

        Raises:
            InvalidBarrelEntryError: if ``barrel_id`` is invalid.
            MetadataValidationError: if no entry exists for ``barrel_id``.
        """
        if not _is_int(barrel_id) or barrel_id < 0:
            raise InvalidBarrelEntryError(
                f"barrel_id must be a non-negative integer, got {barrel_id!r}"
            )
        try:
            return self._barrels[barrel_id][3]
        except KeyError:
            raise MetadataValidationError(
                f"no metadata entry for barrel_id {barrel_id}"
            ) from None

    def _validate_entry(self, barrel_id, start_term_id, end_term_id, term_count, file):
        if not _is_int(barrel_id) or barrel_id < 0:
            raise InvalidBarrelEntryError(
                f"barrel_id must be a non-negative integer, got {barrel_id!r}"
            )
        if not _is_int(start_term_id) or not _is_int(end_term_id):
            raise InvalidBarrelEntryError(
                f"term-ID range bounds must be integers, got "
                f"{start_term_id!r}-{end_term_id!r}"
            )
        expected_start = barrel_id * self.barrel_capacity + 1
        expected_end = (barrel_id + 1) * self.barrel_capacity
        if start_term_id != expected_start or end_term_id != expected_end:
            raise InvalidBarrelEntryError(
                f"barrel {barrel_id} must have assigned range "
                f"{expected_start}-{expected_end}, got "
                f"{start_term_id}-{end_term_id}"
            )
        if start_term_id < 1:
            raise InvalidBarrelEntryError(
                f"start_term_id must be >= 1, got {start_term_id}"
            )
        if end_term_id < start_term_id:
            raise InvalidBarrelEntryError(
                f"end_term_id ({end_term_id}) must be >= start_term_id ({start_term_id})"
            )
        span = end_term_id - start_term_id + 1
        if span > self.barrel_capacity:
            raise InvalidBarrelEntryError(
                f"range {start_term_id}-{end_term_id} spans {span} IDs, "
                f"exceeding barrel_capacity {self.barrel_capacity}"
            )
        if not _is_int(term_count):
            raise InvalidBarrelEntryError(
                f"term_count must be an integer, got {term_count!r}"
            )
        if term_count <= 0:
            raise InvalidBarrelEntryError(
                f"empty barrels are not allowed (term_count={term_count})"
            )
        if term_count > span:
            raise InvalidBarrelEntryError(
                f"term_count ({term_count}) exceeds range size ({span})"
            )
        _check_relative_file(file)

    # --------------------------------------------------------------- validate
    def validate(self):
        """Re-check every entry and the cross-entry rules.

        Raises a BarrelMetadataError subclass on the first problem found.
        """
        _check_capacity(self.barrel_capacity)

        seen_files = {}
        ordered = sorted(self._barrels.items(), key=lambda kv: kv[1][0])
        previous = None
        for barrel_id, (start, end, count, file) in ordered:
            self._validate_entry(barrel_id, start, end, count, file)
            if file in seen_files:
                raise DuplicateBarrelError(
                    f"file {file!r} used by barrels {seen_files[file]} and {barrel_id}"
                )
            seen_files[file] = barrel_id
            if previous is not None and start <= previous[1]:
                raise OverlappingRangeError(
                    f"barrel {barrel_id} range {start}-{end} overlaps "
                    f"barrel {previous[0]} range {previous[2]}-{previous[1]}"
                )
            previous = (barrel_id, end, start)

        # total_terms / barrel_count are derived from the entries, so they are
        # consistent by construction here; declared values are checked in
        # from_dict() when loading.
        return True

    # ---------------------------------------------------------- serialization
    def to_dict(self):
        barrels = [
            {
                "barrel_id": barrel_id,
                "start_term_id": start,
                "end_term_id": end,
                "term_count": count,
                "file": file,
            }
            for barrel_id, (start, end, count, file) in sorted(
                self._barrels.items(), key=lambda kv: kv[1][0]
            )
        ]
        return {
            "format_version": FORMAT_VERSION,
            "partition_strategy": PARTITION_STRATEGY,
            "barrel_capacity": self.barrel_capacity,
            "total_terms": self.total_terms,
            "barrel_count": self.barrel_count,
            "barrels": barrels,
        }

    @classmethod
    def from_dict(cls, data):
        """Build and validate metadata from a dict in the agreed schema."""
        if not isinstance(data, dict):
            raise MetadataValidationError("metadata must be a JSON object")

        required = (
            "format_version",
            "partition_strategy",
            "barrel_capacity",
            "total_terms",
            "barrel_count",
            "barrels",
        )
        missing = [key for key in required if key not in data]
        if missing:
            raise MetadataValidationError(f"missing metadata fields: {missing}")

        if data["format_version"] != FORMAT_VERSION or not _is_int(data["format_version"]):
            raise MetadataValidationError(
                f"unsupported format_version {data['format_version']!r}; "
                f"expected {FORMAT_VERSION}"
            )
        if data["partition_strategy"] != PARTITION_STRATEGY:
            raise MetadataValidationError(
                f"partition_strategy must be {PARTITION_STRATEGY!r}, "
                f"got {data['partition_strategy']!r}"
            )
        if not isinstance(data["barrels"], list):
            raise MetadataValidationError("'barrels' must be a list")

        for field in ("total_terms", "barrel_count"):
            value = data[field]
            if not _is_int(value) or value < 0:
                raise MetadataValidationError(
                    f"{field} must be a non-negative integer, got {value!r}"
                )

        metadata = cls(data["barrel_capacity"])
        required_entry = ("barrel_id", "start_term_id", "end_term_id", "term_count", "file")
        for position, entry in enumerate(data["barrels"]):
            if not isinstance(entry, dict):
                raise InvalidBarrelEntryError(f"barrel entry {position} must be an object")
            missing = [key for key in required_entry if key not in entry]
            if missing:
                raise InvalidBarrelEntryError(
                    f"barrel entry {position} missing fields: {missing}"
                )
            metadata.add_barrel(*(entry[key] for key in required_entry))

        if data["barrel_count"] != metadata.barrel_count:
            raise MetadataValidationError(
                f"barrel_count {data['barrel_count']!r} does not match "
                f"{metadata.barrel_count} barrel entries"
            )
        if data["total_terms"] != metadata.total_terms:
            raise MetadataValidationError(
                f"total_terms {data['total_terms']!r} does not match sum of "
                f"barrel term counts ({metadata.total_terms})"
            )

        metadata.validate()
        return metadata

    def save(self, output_path):
        """Validate, then atomically write metadata as JSON to ``output_path``."""
        self.validate()
        output_path = os.fspath(output_path)
        directory = os.path.dirname(os.path.abspath(output_path))
        os.makedirs(directory, exist_ok=True)

        fd, tmp_path = tempfile.mkstemp(dir=directory, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(self.to_dict(), handle, indent=2)
                handle.write("\n")
            os.replace(tmp_path, output_path)
        except BaseException:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
            raise
        return output_path

    @classmethod
    def load(cls, metadata_path):
        """Load and validate metadata from a JSON file."""
        metadata_path = os.fspath(metadata_path)
        try:
            with open(metadata_path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except FileNotFoundError:
            raise MetadataLoadError(f"metadata file not found: {metadata_path}") from None
        except json.JSONDecodeError as exc:
            raise MetadataLoadError(
                f"malformed JSON in {metadata_path}: {exc}"
            ) from exc
        except (OSError, UnicodeDecodeError) as exc:
            raise MetadataLoadError(f"cannot read {metadata_path}: {exc}") from exc
        return cls.from_dict(data)

    # ----------------------------------------------------------------- dunder
    def __eq__(self, other):
        if not isinstance(other, BarrelMetadata):
            return NotImplemented
        return self.to_dict() == other.to_dict()

    __hash__ = None

    def __len__(self):
        return self.barrel_count

    def __repr__(self):
        return (
            f"BarrelMetadata(barrel_capacity={self.barrel_capacity}, "
            f"barrel_count={self.barrel_count}, total_terms={self.total_terms})"
        )