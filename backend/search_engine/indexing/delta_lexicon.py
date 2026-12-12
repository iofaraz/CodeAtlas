"""Versioned dynamic Lexicon artifacts and a generation-bound read view.

The Phase 3 ``Lexicon`` remains the immutable base. These types describe a
single complete delta snapshot selected by an explicit generation directory;
they never inspect the allocator's private term reservations.
"""

from __future__ import annotations

import json
import os
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Iterable, Iterator, Mapping, Protocol, runtime_checkable

from .lexicon import Lexicon, _normalize_term

DELTA_FORMAT = "codeatlas-delta-lexicon"
BASE_DF_FORMAT = "codeatlas-base-term-df-delta"
DELTA_FORMAT_VERSION = 1
DELTA_LEXICON_FILENAME = "delta-lexicon.jsonl"
BASE_DF_DELTA_FILENAME = "base-df-increments.jsonl"


class DeltaLexiconFormatError(ValueError):
    """A dynamic Lexicon artifact is malformed or unsupported."""


@runtime_checkable
class LexiconReader(Protocol):
    """Read-only interface shared by base and combined Lexicons."""

    def get_term_id(self, term: str) -> int | None: ...

    def get_term(self, term_id: int) -> str | None: ...

    def get_document_frequency(self, term_id: int) -> int | None: ...


@dataclass(frozen=True)
class DeltaLexiconTerm:
    term_id: int
    term: str
    document_frequency: int


class DeltaLexicon:
    """One generation's complete, published dynamic-term snapshot.

    IDs must increase strictly but may contain gaps. Terms need not follow ID
    or alphabetical order. ``document_frequency`` is the frequency visible in
    this complete generation snapshot, not an allocator reservation count.
    """

    def __init__(
        self,
        generation_id: str,
        records: Iterable[DeltaLexiconTerm | Mapping[str, object]],
    ) -> None:
        self.generation_id = _validate_generation_id(generation_id)
        parsed: list[DeltaLexiconTerm] = []
        seen_terms: set[str] = set()
        previous_id = 0
        for offset, raw in enumerate(records, start=1):
            record = _parse_term_record(raw, f"record {offset}")
            if record.term_id <= previous_id:
                raise DeltaLexiconFormatError(
                    f"record {offset}: term IDs must be strictly increasing"
                )
            if record.term in seen_terms:
                raise DeltaLexiconFormatError(
                    f"record {offset}: duplicate normalized term {record.term!r}"
                )
            previous_id = record.term_id
            seen_terms.add(record.term)
            parsed.append(record)
        self.records = tuple(parsed)
        self.term_to_id = MappingProxyType({row.term: row.term_id for row in parsed})
        self.id_to_term = MappingProxyType({row.term_id: row.term for row in parsed})
        self.document_frequency = MappingProxyType(
            {row.term_id: row.document_frequency for row in parsed}
        )

    @classmethod
    def load(
        cls,
        path: str | os.PathLike[str],
        *,
        expected_generation_id: str | None = None,
    ) -> "DeltaLexicon":
        source = Path(path)
        header, rows = _read_artifact(source, DELTA_FORMAT)
        generation_id = _header_generation(header, source)
        if expected_generation_id is not None and generation_id != expected_generation_id:
            raise DeltaLexiconFormatError(
                f"{source}: artifact generation {generation_id!r} does not match "
                f"requested generation {expected_generation_id!r}"
            )
        parsed = []
        for line_number, row in rows:
            parsed.append(_parse_term_record(row, f"{source}:{line_number}"))
        try:
            return cls(generation_id, parsed)
        except DeltaLexiconFormatError as error:
            raise DeltaLexiconFormatError(f"{source}: {error}") from error

    def save(self, path: str | os.PathLike[str]) -> Path:
        target = Path(path)
        header = {
            "format": DELTA_FORMAT,
            "version": DELTA_FORMAT_VERSION,
            "generation_id": self.generation_id,
        }
        lines = [header, *(
            {
                "term_id": row.term_id,
                "term": row.term,
                "df": row.document_frequency,
            }
            for row in self.records
        )]
        _atomic_write_jsonl(target, lines)
        return target


@dataclass(frozen=True)
class BaseTermDfIncrement:
    term_id: int
    doc_id: int
    increment: int = 1


class BaseTermDfDelta:
    """Per-document DF increments for base terms in one complete snapshot.

    A row represents one document's one contribution to one term. Keeping the
    source ``doc_id`` makes duplicate contributions detectable on load.
    """

    def __init__(
        self,
        generation_id: str,
        records: Iterable[BaseTermDfIncrement | Mapping[str, object]],
    ) -> None:
        self.generation_id = _validate_generation_id(generation_id)
        parsed: list[BaseTermDfIncrement] = []
        seen: set[tuple[int, int]] = set()
        for offset, raw in enumerate(records, start=1):
            record = _parse_df_record(raw, f"record {offset}")
            key = (record.doc_id, record.term_id)
            if key in seen:
                raise DeltaLexiconFormatError(
                    f"record {offset}: document {record.doc_id} increments term "
                    f"{record.term_id} more than once"
                )
            seen.add(key)
            parsed.append(record)
        self.records = tuple(sorted(parsed, key=lambda row: (row.term_id, row.doc_id)))
        counts = Counter(row.term_id for row in parsed)
        self.increments = MappingProxyType(dict(counts))

    @classmethod
    def from_document_terms(
        cls,
        generation_id: str,
        document_terms: Iterable[tuple[int, Iterable[int]]],
    ) -> "BaseTermDfDelta":
        """Build one-increment-per-distinct-term rows for each input document."""
        records: list[BaseTermDfIncrement] = []
        seen_documents: set[int] = set()
        for doc_id, term_ids in document_terms:
            _require_positive_integer(doc_id, "doc_id")
            if doc_id in seen_documents:
                raise DeltaLexiconFormatError(f"duplicate document ID {doc_id}")
            seen_documents.add(doc_id)
            distinct_term_ids: set[int] = set()
            for term_id in term_ids:
                _require_positive_integer(term_id, "term_id")
                distinct_term_ids.add(term_id)
            records.extend(
                BaseTermDfIncrement(term_id=term_id, doc_id=doc_id)
                for term_id in sorted(distinct_term_ids)
            )
        return cls(generation_id, records)

    @classmethod
    def load(
        cls,
        path: str | os.PathLike[str],
        *,
        expected_generation_id: str | None = None,
    ) -> "BaseTermDfDelta":
        source = Path(path)
        header, rows = _read_artifact(source, BASE_DF_FORMAT)
        generation_id = _header_generation(header, source)
        if expected_generation_id is not None and generation_id != expected_generation_id:
            raise DeltaLexiconFormatError(
                f"{source}: artifact generation {generation_id!r} does not match "
                f"requested generation {expected_generation_id!r}"
            )
        parsed = []
        for line_number, row in rows:
            parsed.append(_parse_df_record(row, f"{source}:{line_number}"))
        try:
            return cls(generation_id, parsed)
        except DeltaLexiconFormatError as error:
            raise DeltaLexiconFormatError(f"{source}: {error}") from error

    def save(self, path: str | os.PathLike[str]) -> Path:
        target = Path(path)
        header = {
            "format": BASE_DF_FORMAT,
            "version": DELTA_FORMAT_VERSION,
            "generation_id": self.generation_id,
        }
        lines = [header, *(
            {"term_id": row.term_id, "doc_id": row.doc_id, "increment": row.increment}
            for row in self.records
        )]
        _atomic_write_jsonl(target, lines)
        return target


class CombinedLexicon:
    """Immutable base-plus-delta view for one explicitly selected generation."""

    def __init__(
        self,
        base: Lexicon,
        delta: DeltaLexicon,
        base_df_delta: BaseTermDfDelta,
        *,
        generation_id: str | None = None,
    ) -> None:
        if not isinstance(base, Lexicon):
            raise TypeError("base must be a Phase 3 Lexicon")
        base.validate()
        if not isinstance(delta, DeltaLexicon):
            raise TypeError("delta must be a DeltaLexicon")
        if not isinstance(base_df_delta, BaseTermDfDelta):
            raise TypeError("base_df_delta must be a BaseTermDfDelta")
        selected_generation = _validate_generation_id(
            generation_id if generation_id is not None else delta.generation_id
        )
        if delta.generation_id != selected_generation:
            raise DeltaLexiconFormatError("delta Lexicon belongs to a different generation")
        if base_df_delta.generation_id != selected_generation:
            raise DeltaLexiconFormatError("base DF delta belongs to a different generation")

        base_terms = dict(base.term_to_id)
        base_ids = dict(base.id_to_term)
        base_frequencies = dict(base.document_frequency)
        dynamic_terms = dict(delta.term_to_id)
        dynamic_ids = dict(delta.id_to_term)
        dynamic_frequencies = dict(delta.document_frequency)

        duplicate_terms = set(base_terms).intersection(dynamic_terms)
        if duplicate_terms:
            raise DeltaLexiconFormatError(
                "base and delta contain duplicate normalized term(s): "
                + ", ".join(sorted(duplicate_terms))
            )
        duplicate_ids = set(base_ids).intersection(dynamic_ids)
        if duplicate_ids:
            raise DeltaLexiconFormatError(
                "base and delta contain conflicting term ID(s): "
                + ", ".join(str(term_id) for term_id in sorted(duplicate_ids))
            )
        maximum_base_id = max(base_ids, default=0)
        if any(term_id <= maximum_base_id for term_id in dynamic_ids):
            raise DeltaLexiconFormatError(
                "dynamic term IDs must be above the maximum base term ID"
            )

        combined_frequencies = dict(base_frequencies)
        for term_id, increment in base_df_delta.increments.items():
            if term_id not in base_ids:
                raise DeltaLexiconFormatError(
                    f"base DF delta references non-base term ID {term_id}"
                )
            if isinstance(increment, bool) or not isinstance(increment, int) or increment < 0:
                raise DeltaLexiconFormatError(
                    f"base DF increment for term ID {term_id} must be non-negative"
                )
            combined_frequencies[term_id] += increment
        combined_frequencies.update(dynamic_frequencies)

        self.generation_id = selected_generation
        self.base_lexicon = base
        self._term_to_id = MappingProxyType({**base_terms, **dynamic_terms})
        self._id_to_term = MappingProxyType({**base_ids, **dynamic_ids})
        self.document_frequency = MappingProxyType(combined_frequencies)
        self._terms_alphabetical = tuple(
            sorted(
                (term, combined_frequencies[term_id])
                for term, term_id in self._term_to_id.items()
            )
        )

    @classmethod
    def load(
        cls,
        base: Lexicon,
        generation_directory: str | os.PathLike[str],
        *,
        generation_id: str,
    ) -> "CombinedLexicon":
        """Load only artifacts in the caller-selected generation directory."""
        directory = Path(generation_directory)
        delta = DeltaLexicon.load(
            directory / DELTA_LEXICON_FILENAME,
            expected_generation_id=generation_id,
        )
        base_df_delta = BaseTermDfDelta.load(
            directory / BASE_DF_DELTA_FILENAME,
            expected_generation_id=generation_id,
        )
        return cls(base, delta, base_df_delta, generation_id=generation_id)

    def get_term_id(self, term: str) -> int | None:
        try:
            normalized = _normalize_term(term)
        except ValueError:
            return None
        return self._term_to_id.get(normalized) if normalized else None

    def get_term(self, term_id: int) -> str | None:
        if isinstance(term_id, bool) or not isinstance(term_id, int) or term_id < 1:
            return None
        return self._id_to_term.get(term_id)

    def get_document_frequency(self, term_id: int) -> int | None:
        if isinstance(term_id, bool) or not isinstance(term_id, int) or term_id < 1:
            return None
        return self.document_frequency.get(term_id)

    def iter_terms(self) -> Iterator[tuple[str, int]]:
        """Yield ``(normalized_term, combined_df)`` in alphabetical order."""
        return iter(self._terms_alphabetical)


def _parse_term_record(raw: object, where: str) -> DeltaLexiconTerm:
    if isinstance(raw, DeltaLexiconTerm):
        term_id, term, df = raw.term_id, raw.term, raw.document_frequency
    elif isinstance(raw, Mapping):
        if set(raw) != {"term_id", "term", "df"}:
            raise DeltaLexiconFormatError(f"{where}: expected exactly term_id, term, df")
        term_id, term, df = raw["term_id"], raw["term"], raw["df"]
    else:
        raise DeltaLexiconFormatError(f"{where}: record must be an object")
    _require_positive_integer(term_id, f"{where}: term_id")
    if not isinstance(term, str):
        raise DeltaLexiconFormatError(f"{where}: term must be a string")
    try:
        normalized = _normalize_term(term)
    except ValueError as error:
        raise DeltaLexiconFormatError(f"{where}: invalid term") from error
    if not normalized or normalized != term:
        raise DeltaLexiconFormatError(f"{where}: term must be non-empty and normalized")
    _require_positive_integer(df, f"{where}: df")
    return DeltaLexiconTerm(term_id, term, df)


def _parse_df_record(raw: object, where: str) -> BaseTermDfIncrement:
    if isinstance(raw, BaseTermDfIncrement):
        term_id, doc_id, increment = raw.term_id, raw.doc_id, raw.increment
    elif isinstance(raw, Mapping):
        if set(raw) != {"term_id", "doc_id", "increment"}:
            raise DeltaLexiconFormatError(
                f"{where}: expected exactly term_id, doc_id, increment"
            )
        term_id, doc_id, increment = raw["term_id"], raw["doc_id"], raw["increment"]
    else:
        raise DeltaLexiconFormatError(f"{where}: record must be an object")
    _require_positive_integer(term_id, f"{where}: term_id")
    _require_positive_integer(doc_id, f"{where}: doc_id")
    _require_positive_integer(increment, f"{where}: increment")
    if increment != 1:
        raise DeltaLexiconFormatError(
            f"{where}: one document may contribute exactly one increment"
        )
    return BaseTermDfIncrement(term_id, doc_id, increment)


def _require_positive_integer(value: object, name: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise DeltaLexiconFormatError(f"{name} must be a positive integer")


def _validate_generation_id(value: object) -> str:
    if not isinstance(value, str) or not value or value.strip() != value:
        raise DeltaLexiconFormatError("generation_id must be a non-empty trimmed string")
    return value


def _read_artifact(
    path: Path,
    expected_format: str,
) -> tuple[dict[str, object], list[tuple[int, object]]]:
    if not path.is_file():
        raise FileNotFoundError(f"delta Lexicon artifact not found: {path}")
    rows: list[tuple[int, object]] = []
    try:
        with path.open("r", encoding="utf-8") as source:
            first = source.readline()
            if not first:
                raise DeltaLexiconFormatError(f"{path}: missing format header")
            try:
                header = json.loads(first)
            except json.JSONDecodeError as error:
                raise DeltaLexiconFormatError(f"{path}: invalid header JSON") from error
            if not isinstance(header, dict) or set(header) != {
                "format", "version", "generation_id"
            }:
                raise DeltaLexiconFormatError(f"{path}: malformed format header")
            if header["format"] != expected_format:
                raise DeltaLexiconFormatError(f"{path}: unexpected artifact format")
            if (
                isinstance(header["version"], bool)
                or not isinstance(header["version"], int)
                or header["version"] != DELTA_FORMAT_VERSION
            ):
                raise DeltaLexiconFormatError(
                    f"{path}: unsupported format version {header['version']!r}"
                )
            _validate_generation_id(header["generation_id"])
            for line_number, line in enumerate(source, start=2):
                if not line.strip():
                    raise DeltaLexiconFormatError(
                        f"{path}:{line_number}: blank records are not permitted"
                    )
                try:
                    row = json.loads(line)
                except json.JSONDecodeError as error:
                    raise DeltaLexiconFormatError(
                        f"{path}:{line_number}: invalid JSON"
                    ) from error
                rows.append((line_number, row))
    except UnicodeDecodeError as error:
        raise DeltaLexiconFormatError(f"{path}: invalid UTF-8") from error
    return header, rows


def _header_generation(header: Mapping[str, object], path: Path) -> str:
    try:
        return _validate_generation_id(header["generation_id"])
    except DeltaLexiconFormatError as error:
        raise DeltaLexiconFormatError(f"{path}: invalid generation ID") from error


def _atomic_write_jsonl(path: Path, lines: Iterable[Mapping[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    try:
        with temporary.open("w", encoding="utf-8", newline="\n") as target:
            for row in lines:
                target.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
            target.flush()
            os.fsync(target.fileno())
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
