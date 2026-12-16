"""Generation-scoped document and posting artifacts for dynamic content.

Each generation stores only the documents and index segment added by that
generation. A ``DeltaGenerationSnapshot`` explicitly links it to its parent;
loaders never search for a newest directory. Lexicon and base-term DF files
are complete snapshots as required by :mod:`delta_lexicon`.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import uuid
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Iterable, Iterator, Mapping, Sequence

from ..preprocessing.document import Document
from ..preprocessing.normalizer import normalize_text
from ..preprocessing.pipeline import document_to_dict
from ..semantic.document_store import iter_documents as iter_base_documents
from .delta_lexicon import (
    BASE_DF_DELTA_FILENAME,
    DELTA_LEXICON_FILENAME,
    BaseTermDfDelta,
    CombinedLexicon,
    DeltaLexicon,
    DeltaLexiconTerm,
    LexiconReader,
)
from .forward_index import ForwardIndex
from .inverted_index import InvertedIndex
from .lexicon import Lexicon
from .barrels.barrel_storage import BarrelStorage
from .barrels.barrel_validator import BarrelError

GENERATION_FORMAT = "codeatlas-delta-index-generation"
GENERATION_FORMAT_VERSION = 1
GENERATION_MANIFEST_FILENAME = "generation.json"
DELTA_DOCUMENTS_REL_PATH = Path("data/processed/documents.jsonl")
DELTA_FORWARD_REL_PATH = Path("indexes/forward/forward_index.jsonl")
DELTA_INVERTED_REL_PATH = Path("indexes/inverted/inverted_index.jsonl")
DELTA_LEXICON_REL_PATH = Path("indexes/lexicon")
DELTA_BARREL_REL_PATH = Path("indexes/barrels/delta")
DELTA_BARREL_METADATA_FILENAME = "delta_barrel_metadata.json"
DEFAULT_DELTA_BARREL_CAPACITY = 1024

_DOCUMENT_FIELDS = (
    "doc_id",
    "title",
    "body",
    "tags",
    "score",
    "view_count",
    "creation_date",
    "accepted_answer_id",
    "source_url",
    "author_display_name",
    "author_profile_url",
    "title_tokens",
    "body_tokens",
    "tag_tokens",
    "normalized_title",
    "normalized_body",
    "document_length",
    "title_word_count",
    "body_word_count",
    "document_length_words",
)
_GENERATION_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _positive_id(value: object, label: str) -> int:
    if not _is_int(value) or value <= 0:
        raise ValueError(f"{label} must be a positive integer")
    return value


def _generation_id(value: object) -> str:
    if not isinstance(value, str) or not _GENERATION_ID_PATTERN.fullmatch(value):
        raise ValueError("generation_id must be a safe 1-128 character identifier")
    return value


def _canonical_document(value: Document | Mapping[str, Any]) -> dict[str, Any]:
    if isinstance(value, Document):
        document = document_to_dict(value)
    elif isinstance(value, Mapping):
        document = dict(value)
    else:
        raise TypeError("each document must be a processed Document or mapping")
    optional_metadata = {"source_url", "author_display_name", "author_profile_url"}
    for field in optional_metadata:
        document.setdefault(field, None)
    if set(document) != set(_DOCUMENT_FIELDS):
        missing = sorted(set(_DOCUMENT_FIELDS) - set(document))
        extra = sorted(set(document) - set(_DOCUMENT_FIELDS))
        raise ValueError(f"document schema mismatch; missing={missing}, extra={extra}")

    _positive_id(document["doc_id"], "doc_id")
    for field in ("title", "body", "normalized_title", "normalized_body"):
        if not isinstance(document[field], str):
            raise ValueError(f"{field} must be a string")
    if not isinstance(document["tags"], list) or any(
        not isinstance(tag, str) for tag in document["tags"]
    ):
        raise ValueError("tags must be a list of strings")
    for field in ("title_tokens", "body_tokens", "tag_tokens"):
        if not isinstance(document[field], list) or any(
            not isinstance(token, str) for token in document[field]
        ):
            raise ValueError(f"{field} must be a list of strings")
    for field in ("score", "view_count"):
        if not _is_int(document[field]):
            raise ValueError(f"{field} must be an integer")
    if document["view_count"] < 0:
        raise ValueError("view_count must be non-negative")
    if document["creation_date"] is not None and not isinstance(
        document["creation_date"], str
    ):
        raise ValueError("creation_date must be a string or null")
    accepted_answer_id = document["accepted_answer_id"]
    if accepted_answer_id is not None:
        _positive_id(accepted_answer_id, "accepted_answer_id")
    for field in ("source_url", "author_display_name", "author_profile_url"):
        if document[field] is not None and not isinstance(document[field], str):
            raise ValueError(f"{field} must be a string or null")
    for field in (
        "document_length",
        "title_word_count",
        "body_word_count",
        "document_length_words",
    ):
        if not _is_int(document[field]) or document[field] < 0:
            raise ValueError(f"{field} must be a non-negative integer")
    return {field: document[field] for field in _DOCUMENT_FIELDS}


def _read_delta_documents(path: Path) -> tuple[dict[str, Any], ...]:
    if not path.is_file():
        raise FileNotFoundError(f"delta document file not found: {path}")
    documents: list[dict[str, Any]] = []
    previous_doc_id = 0
    try:
        with path.open("r", encoding="utf-8") as source:
            for line_number, line in enumerate(source, start=1):
                if not line.strip():
                    raise ValueError(f"{path}:{line_number}: blank document record")
                try:
                    raw = json.loads(line)
                except json.JSONDecodeError as error:
                    raise ValueError(f"{path}:{line_number}: invalid JSON") from error
                if not isinstance(raw, dict):
                    raise ValueError(f"{path}:{line_number}: document must be an object")
                document = _canonical_document(raw)
                doc_id = document["doc_id"]
                if doc_id <= previous_doc_id:
                    raise ValueError(
                        f"{path}:{line_number}: document IDs must be strictly increasing"
                    )
                documents.append(document)
                previous_doc_id = doc_id
    except UnicodeDecodeError as error:
        raise ValueError(f"{path}: invalid UTF-8") from error
    return tuple(documents)


def _write_documents(path: Path, documents: Sequence[Mapping[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as target:
        for document in sorted(documents, key=lambda row: row["doc_id"]):
            target.write(
                json.dumps(document, ensure_ascii=False, separators=(",", ":"))
                + "\n"
            )
        target.flush()
        os.fsync(target.fileno())


class DeltaDocumentStore:
    """Read base documents plus an explicitly linked dynamic generation chain."""

    def __init__(
        self,
        base_documents_path: str | os.PathLike[str],
        *,
        parent: "DeltaDocumentStore | None" = None,
        generation_id: str = "base",
        generation_documents: Iterable[Mapping[str, Any]] = (),
        base_doc_ids: Iterable[int] | None = None,
        base_offsets: Mapping[int, int] | None = None,
        base_metadata: Mapping[int, Mapping[str, Any]] | None = None,
    ) -> None:
        self.base_documents_path = Path(base_documents_path).resolve()
        self.generation_id = _generation_id(generation_id)
        self.parent = parent
        if parent is not None and parent.base_documents_path != self.base_documents_path:
            raise ValueError("document-store parent belongs to a different base corpus")
        if parent is None:
            if not self.base_documents_path.is_file():
                raise FileNotFoundError(
                    f"base documents not found: {self.base_documents_path}"
                )
            if (base_doc_ids is None) != (base_offsets is None):
                raise ValueError("base_doc_ids and base_offsets must be provided together")
            if base_offsets is None:
                offsets: dict[int, int] = {}
                for offset, document in iter_base_documents(self.base_documents_path):
                    doc_id = _positive_id(document.get("doc_id"), "base doc_id")
                    if doc_id in offsets:
                        raise ValueError(f"duplicate base document ID {doc_id}")
                    offsets[doc_id] = offset
                base_offsets = offsets
                base_doc_ids = offsets
            self._base_offsets = dict(base_offsets)
            self._base_doc_ids = tuple(sorted(base_doc_ids))
            self._base_metadata = {
                doc_id: {
                    "score": int(values.get("score", 0)),
                    "view_count": int(values.get("view_count", 0)),
                }
                for doc_id, values in (base_metadata or {}).items()
            }
            if set(self._base_doc_ids) != set(self._base_offsets):
                raise ValueError("base document IDs and offsets do not match")
            if any(
                not _is_int(doc_id) or doc_id <= 0
                or not _is_int(offset) or offset < 0
                for doc_id, offset in self._base_offsets.items()
            ):
                raise ValueError("base document offsets must map positive IDs to non-negative offsets")
        else:
            self._base_offsets = parent._base_offsets
            self._base_doc_ids = parent._base_doc_ids
            self._base_metadata = parent._base_metadata

        self._generation_documents: dict[int, dict[str, Any]] = {}
        parent_ids = set(parent.doc_ids()) if parent is not None else set()
        for raw_document in generation_documents:
            document = _canonical_document(raw_document)
            doc_id = document["doc_id"]
            if doc_id in parent_ids:
                raise ValueError(f"document ID {doc_id} conflicts with the selected parent")
            if doc_id in self._generation_documents:
                raise ValueError(f"duplicate document ID {doc_id} in generation")
            self._generation_documents[doc_id] = document
        inherited_ids = set(parent.doc_ids()) if parent is not None else set(self._base_doc_ids)
        self._doc_ids = tuple(sorted(inherited_ids | set(self._generation_documents)))

    @classmethod
    def from_generation(
        cls,
        parent: "DeltaDocumentStore",
        generation_directory: str | os.PathLike[str],
        *,
        generation_id: str,
    ) -> "DeltaDocumentStore":
        directory = Path(generation_directory)
        manifest = _read_generation_manifest(
            directory,
            generation_id=generation_id,
            parent_generation_id=parent.generation_id,
        )
        _verify_manifest_artifacts(directory, manifest)
        documents = _read_delta_documents(directory / DELTA_DOCUMENTS_REL_PATH)
        return cls(
            parent.base_documents_path,
            parent=parent,
            generation_id=generation_id,
            generation_documents=documents,
        )

    @property
    def generation_documents(self) -> tuple[dict[str, Any], ...]:
        return tuple(
            dict(self._generation_documents[doc_id])
            for doc_id in sorted(self._generation_documents)
        )

    @property
    def all_delta_documents(self) -> tuple[dict[str, Any], ...]:
        parent_documents = self.parent.all_delta_documents if self.parent else ()
        return parent_documents + self.generation_documents

    def doc_ids(self) -> list[int]:
        return list(self._doc_ids)

    @property
    def document_count(self) -> int:
        return len(self._doc_ids)

    def iter_documents(self) -> Iterator[tuple[int, dict[str, Any]]]:
        merged: dict[int, dict[str, Any]] = {}
        if self.parent is not None:
            merged.update(self.parent.get_many(self.parent.doc_ids()))
        else:
            merged.update(self.get_many(self._base_doc_ids))
        merged.update(self._generation_documents)
        for doc_id in sorted(merged):
            yield doc_id, dict(merged[doc_id])

    def get_many(self, doc_ids: Iterable[int]) -> dict[int, dict[str, Any]]:
        requested = list(dict.fromkeys(doc_ids))
        if any(not _is_int(doc_id) or doc_id <= 0 for doc_id in requested):
            raise ValueError("requested document IDs must be positive integers")
        if self.parent:
            found = self.parent.get_many(requested)
        else:
            found: dict[int, dict[str, Any]] = {}
            with self.base_documents_path.open("rb") as source:
                for doc_id in requested:
                    offset = self._base_offsets.get(doc_id)
                    if offset is None:
                        continue
                    source.seek(offset)
                    document = json.loads(source.readline())
                    if document.get("doc_id") != doc_id:
                        raise ValueError(f"base document offset for ID {doc_id} is inconsistent")
                    document.setdefault(
                        "source_url",
                        f"https://cs.stackexchange.com/questions/{doc_id}",
                    )
                    found[doc_id] = document
        for doc_id in requested:
            if doc_id in self._generation_documents:
                found[doc_id] = dict(self._generation_documents[doc_id])
        return found

    def get_metadata_many(self, doc_ids: Iterable[int]) -> dict[int, dict[str, int]]:
        """Return ranking metadata without reading document bodies from JSONL."""
        requested = list(dict.fromkeys(doc_ids))
        if any(not _is_int(doc_id) or doc_id <= 0 for doc_id in requested):
            raise ValueError("requested document IDs must be positive integers")
        found = (
            self.parent.get_metadata_many(requested)
            if self.parent is not None
            else {
                doc_id: dict(self._base_metadata[doc_id])
                for doc_id in requested
                if doc_id in self._base_metadata
            }
        )
        for doc_id in requested:
            document = self._generation_documents.get(doc_id)
            if document is not None:
                found[doc_id] = {
                    "score": int(document.get("score", 0)),
                    "view_count": int(document.get("view_count", 0)),
                }
        return found


class DeltaForwardIndex:
    """A Phase 3 Forward Index segment bound to a generation ID."""

    def __init__(self, generation_id: str, index: ForwardIndex) -> None:
        self.generation_id = _generation_id(generation_id)
        if not isinstance(index, ForwardIndex):
            raise TypeError("index must be a ForwardIndex")
        self.index = index

    def save(self, generation_directory: str | os.PathLike[str]) -> Path:
        return self.index.save(generation_directory)

    @classmethod
    def load(
        cls,
        generation_directory: str | os.PathLike[str],
        lexicon: LexiconReader,
        *,
        expected_generation_id: str,
    ) -> "DeltaForwardIndex":
        directory = Path(generation_directory)
        manifest = _read_generation_manifest(directory, generation_id=expected_generation_id)
        _verify_manifest_artifacts(directory, manifest)
        return cls(
            expected_generation_id,
            ForwardIndex.load(directory, lexicon),
        )


class DeltaInvertedIndex:
    """A Phase 3 Inverted Index segment bound to a generation ID."""

    def __init__(self, generation_id: str, index: InvertedIndex) -> None:
        self.generation_id = _generation_id(generation_id)
        if not isinstance(index, InvertedIndex):
            raise TypeError("index must be an InvertedIndex")
        self.index = index

    def save(self, generation_directory: str | os.PathLike[str]) -> Path:
        return self.index.save(generation_directory)

    @classmethod
    def load(
        cls,
        generation_directory: str | os.PathLike[str],
        *,
        expected_generation_id: str,
        forward: DeltaForwardIndex,
        lexicon: LexiconReader,
    ) -> "DeltaInvertedIndex":
        directory = Path(generation_directory)
        manifest = _read_generation_manifest(directory, generation_id=expected_generation_id)
        _verify_manifest_artifacts(directory, manifest)
        loaded = cls(expected_generation_id, InvertedIndex.load(directory))
        loaded.validate_against_forward(forward, lexicon)
        return loaded

    def validate_against_forward(
        self,
        forward: DeltaForwardIndex,
        lexicon: LexiconReader,
    ) -> bool:
        if self.generation_id != forward.generation_id:
            raise ValueError("Forward and Inverted Index generations differ")
        self.index.validate()
        forward.index.validate(lexicon)
        expected: dict[tuple[int, int], tuple[int, int, int]] = {}
        forward_doc_ids: set[int] = set()
        for doc_id, entries in forward.index.iter_documents():
            if doc_id in forward_doc_ids:
                raise ValueError(f"duplicate Forward Index document ID {doc_id}")
            forward_doc_ids.add(doc_id)
            for entry in entries:
                if lexicon.get_term(entry.term_id) is None:
                    raise ValueError(
                        f"Forward Index references unknown term ID {entry.term_id}"
                    )
                expected[(entry.term_id, doc_id)] = (
                    entry.title_tf,
                    entry.body_tf,
                    entry.tag_tf,
                )

        actual: dict[tuple[int, int], tuple[int, int, int]] = {}
        for term_id, postings in self.index.get_index().items():
            if lexicon.get_term(term_id) is None:
                raise ValueError(f"Inverted Index references unknown term ID {term_id}")
            for posting in postings:
                doc_id = posting["doc_id"]
                if doc_id not in forward_doc_ids:
                    raise ValueError(
                        f"Inverted Index posting references unknown document ID {doc_id}"
                    )
                key = (term_id, doc_id)
                if key in actual:
                    raise ValueError(
                        f"duplicate Inverted Index posting for term {term_id}, document {doc_id}"
                    )
                actual[key] = (
                    posting["title_tf"],
                    posting["body_tf"],
                    posting["tag_tf"],
                )
        if actual != expected:
            missing = sorted(set(expected) - set(actual))
            extra = sorted(set(actual) - set(expected))
            mismatched = sorted(
                key for key in set(expected) & set(actual) if expected[key] != actual[key]
            )
            raise ValueError(
                f"Forward/Inverted mismatch: missing={missing[:5]}, "
                f"extra={extra[:5]}, tf_mismatch={mismatched[:5]}"
            )
        return True


@dataclass(frozen=True)
class DeltaBarrelEntry:
    barrel_id: int
    first_term_id: int
    last_term_id: int
    term_count: int
    posting_count: int
    file: str
    sha256: str


class DeltaBarrelStore:
    """Generation-specific barrel namespace using Phase 4 record validation."""

    def __init__(
        self,
        generation_directory: str | os.PathLike[str],
        *,
        expected_generation_id: str,
        lexicon: LexiconReader,
    ) -> None:
        self.generation_directory = Path(generation_directory)
        self.generation_id = _generation_id(expected_generation_id)
        self.lexicon = lexicon
        metadata_path = self.generation_directory / "indexes" / "barrels" / DELTA_BARREL_METADATA_FILENAME
        try:
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise FileNotFoundError(f"delta barrel metadata missing: {metadata_path}") from None
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ValueError(f"cannot read delta barrel metadata: {error}") from error
        self._storage = BarrelStorage(self.generation_directory / DELTA_BARREL_REL_PATH)
        self.barrel_capacity, self.entries = self._validate_metadata(metadata)
        self._entries_by_id = {entry.barrel_id: entry for entry in self.entries}
        expected_files = {entry.file for entry in self.entries}
        barrel_dir = self.generation_directory / DELTA_BARREL_REL_PATH
        actual_files = (
            {
                path.relative_to(self.generation_directory / "indexes" / "barrels").as_posix()
                for path in barrel_dir.rglob("*")
                if path.is_file()
            }
            if barrel_dir.exists()
            else set()
        )
        if expected_files != actual_files:
            raise ValueError("delta barrel files do not match generation metadata")

    def _validate_metadata(self, metadata: object) -> tuple[int, tuple[DeltaBarrelEntry, ...]]:
        if not isinstance(metadata, dict) or set(metadata) != {
            "format",
            "version",
            "generation_id",
            "barrel_capacity",
            "barrels",
        }:
            raise ValueError("malformed delta barrel metadata")
        if (
            metadata["format"] != "codeatlas-delta-barrels"
            or isinstance(metadata["version"], bool)
            or not isinstance(metadata["version"], int)
            or metadata["version"] != 1
        ):
            raise ValueError("unsupported delta barrel metadata format")
        if metadata["generation_id"] != self.generation_id:
            raise ValueError("delta barrel metadata belongs to another generation")
        capacity = metadata["barrel_capacity"]
        if not _is_int(capacity) or capacity <= 0:
            raise ValueError("barrel_capacity must be a positive integer")
        raw_entries = metadata["barrels"]
        if not isinstance(raw_entries, list):
            raise ValueError("barrels must be a list")
        entries: list[DeltaBarrelEntry] = []
        seen_ids: set[int] = set()
        seen_files: set[str] = set()
        previous_id = -1
        for position, raw in enumerate(raw_entries):
            fields = {
                "barrel_id",
                "first_term_id",
                "last_term_id",
                "term_count",
                "posting_count",
                "file",
                "sha256",
            }
            if not isinstance(raw, dict) or set(raw) != fields:
                raise ValueError(f"barrel metadata entry {position} is malformed")
            for field in (
                "barrel_id",
                "first_term_id",
                "last_term_id",
                "term_count",
                "posting_count",
            ):
                if not _is_int(raw[field]) or raw[field] < 0:
                    raise ValueError(f"barrel {field} must be a non-negative integer")
            barrel_id = raw["barrel_id"]
            first, last = raw["first_term_id"], raw["last_term_id"]
            if barrel_id <= previous_id or barrel_id in seen_ids:
                raise ValueError("delta barrel IDs must be unique and increasing")
            if first <= 0 or last < first:
                raise ValueError("invalid delta barrel term bounds")
            if (first - 1) // capacity != barrel_id or (last - 1) // capacity != barrel_id:
                raise ValueError("delta barrel term range does not match its bucket")
            if raw["term_count"] <= 0 or raw["posting_count"] <= 0:
                raise ValueError("empty delta barrels are not permitted")
            file = raw["file"]
            pure = PurePosixPath(file) if isinstance(file, str) else None
            if (
                pure is None
                or pure.is_absolute()
                or ".." in pure.parts
                or len(pure.parts) != 2
                or pure.parts[0] != "delta"
            ):
                raise ValueError("delta barrel file must be a safe relative delta path")
            expected_file = f"delta/{BarrelStorage.get_barrel_filename(raw['barrel_id'])}"
            if file != expected_file:
                raise ValueError("delta barrel filename does not match its bucket ID")
            digest = raw["sha256"]
            if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
                raise ValueError("delta barrel sha256 must be a lowercase SHA-256 digest")
            if file in seen_files:
                raise ValueError("duplicate delta barrel file")
            path = self.generation_directory / "indexes" / "barrels" / Path(*pure.parts)
            if not path.is_file() or _sha256_file(path) != digest:
                raise ValueError(f"delta barrel is missing or has a checksum mismatch: {file}")
            try:
                summary = self._storage.validate_barrel(path)
            except BarrelError as error:
                raise ValueError(f"invalid delta barrel {file}: {error}") from error
            if (summary.term_count, summary.posting_count) != (
                raw["term_count"],
                raw["posting_count"],
            ):
                raise ValueError(f"delta barrel counts disagree with metadata: {file}")
            if (summary.first_term_id, summary.last_term_id) != (first, last):
                raise ValueError(f"delta barrel term bounds disagree with metadata: {file}")
            entries.append(
                DeltaBarrelEntry(
                    barrel_id,
                    first,
                    last,
                    raw["term_count"],
                    raw["posting_count"],
                    file,
                    digest,
                )
            )
            previous_id = barrel_id
            seen_ids.add(barrel_id)
            seen_files.add(file)
        return capacity, tuple(entries)

    @classmethod
    def write(
        cls,
        generation_directory: str | os.PathLike[str],
        generation_id: str,
        inverted: InvertedIndex,
        lexicon: LexiconReader,
        *,
        barrel_capacity: int = DEFAULT_DELTA_BARREL_CAPACITY,
    ) -> "DeltaBarrelStore":
        if not _is_int(barrel_capacity) or barrel_capacity <= 0:
            raise ValueError("barrel_capacity must be a positive integer")
        generation_id = _generation_id(generation_id)
        root = Path(generation_directory)
        barrel_directory = root / DELTA_BARREL_REL_PATH
        grouped: dict[int, list[dict[str, Any]]] = defaultdict(list)
        for term_id, postings in sorted(inverted.get_index().items()):
            if lexicon.get_term(term_id) is None:
                raise ValueError(f"Inverted Index references unknown term ID {term_id}")
            bucket = (term_id - 1) // barrel_capacity
            grouped[bucket].append(
                {
                    "term_id": term_id,
                    "df": len(postings),
                    "postings": postings,
                }
            )
        storage = BarrelStorage(barrel_directory)
        entries: list[DeltaBarrelEntry] = []
        for barrel_id, records in sorted(grouped.items()):
            result = storage.write_barrel(barrel_id, records)
            relative_file = (Path("delta") / result.file).as_posix()
            entries.append(
                DeltaBarrelEntry(
                    barrel_id=barrel_id,
                    first_term_id=result.first_term_id,
                    last_term_id=result.last_term_id,
                    term_count=result.term_count,
                    posting_count=result.posting_count,
                    file=relative_file,
                    sha256=_sha256_file(result.path),
                )
            )
        metadata = {
            "format": "codeatlas-delta-barrels",
            "version": 1,
            "generation_id": generation_id,
            "barrel_capacity": barrel_capacity,
            "barrels": [
                {
                    "barrel_id": row.barrel_id,
                    "first_term_id": row.first_term_id,
                    "last_term_id": row.last_term_id,
                    "term_count": row.term_count,
                    "posting_count": row.posting_count,
                    "file": row.file,
                    "sha256": row.sha256,
                }
                for row in entries
            ],
        }
        metadata_path = root / "indexes" / "barrels" / DELTA_BARREL_METADATA_FILENAME
        _atomic_write_json(metadata_path, metadata)
        return cls(root, expected_generation_id=generation_id, lexicon=lexicon)

    def load_for_terms(
        self,
        term_ids: Iterable[int],
        *,
        expected_generation_id: str | None = None,
    ) -> dict[int, dict[str, Any]]:
        if expected_generation_id is not None and expected_generation_id != self.generation_id:
            raise ValueError("requested generation does not match delta barrel store")
        requested: set[int] = set()
        for term_id in term_ids:
            _positive_id(term_id, "term_id")
            requested.add(term_id)
        buckets = {(term_id - 1) // self.barrel_capacity for term_id in requested}
        result: dict[int, dict[str, Any]] = {}
        for bucket in sorted(buckets):
            entry = self._entries_by_id.get(bucket)
            if entry is None:
                continue
            path = self.generation_directory / "indexes" / "barrels" / Path(entry.file)
            for record in self._storage.load_barrel(path):
                term_id = record["term_id"]
                if term_id not in requested:
                    continue
                if self.lexicon.get_term(term_id) is None:
                    raise ValueError(f"delta barrel references unknown term ID {term_id}")
                result[term_id] = record
        return result

    def validate_against_inverted(self, inverted: InvertedIndex) -> bool:
        term_ids = sorted(inverted.get_index())
        records = self.load_for_terms(term_ids, expected_generation_id=self.generation_id)
        expected = {
            term_id: {
                "term_id": term_id,
                "df": len(postings),
                "postings": postings,
            }
            for term_id, postings in inverted.get_index().items()
        }
        if records != expected:
            raise ValueError("delta barrels do not match the Inverted Index segment")
        recorded_terms = sum(entry.term_count for entry in self.entries)
        if recorded_terms != len(expected):
            raise ValueError("delta barrel metadata contains unreferenced term records")
        return True


class DeltaGenerationSnapshot:
    """A selected immutable generation and its explicit parent chain."""

    def __init__(
        self,
        *,
        base_root: Path,
        generation_id: str,
        generation_directory: Path | None,
        parent_generation: "DeltaGenerationSnapshot | None",
        base_lexicon: Lexicon,
        delta_lexicon: DeltaLexicon,
        base_df_delta: BaseTermDfDelta,
        combined_lexicon: CombinedLexicon,
        document_store: DeltaDocumentStore,
        delta_forward_index: DeltaForwardIndex,
        delta_inverted_index: DeltaInvertedIndex,
        delta_barrels: DeltaBarrelStore | None,
    ) -> None:
        self.base_root = base_root.resolve()
        self.generation_id = _generation_id(generation_id)
        self.generation_directory = generation_directory
        self.parent_generation = parent_generation
        self.base_lexicon = base_lexicon
        self.delta_lexicon = delta_lexicon
        self.base_df_delta = base_df_delta
        self.combined_lexicon = combined_lexicon
        self.document_store = document_store
        self.delta_forward_index = delta_forward_index
        self.delta_inverted_index = delta_inverted_index
        self.delta_barrels = delta_barrels

    @classmethod
    def from_base(
        cls,
        base_root: str | os.PathLike[str],
        *,
        generation_id: str = "base",
        base_snapshot=None,
    ) -> "DeltaGenerationSnapshot":
        root = Path(base_root).resolve()
        generation_id = _generation_id(generation_id)
        base_lexicon = (
            base_snapshot.lexicon
            if base_snapshot is not None
            else Lexicon.load(root)
        )
        delta_lexicon = DeltaLexicon(generation_id, [])
        base_df_delta = BaseTermDfDelta(generation_id, [])
        combined = CombinedLexicon(base_lexicon, delta_lexicon, base_df_delta)
        store = DeltaDocumentStore(
            root / "data" / "processed" / "documents.jsonl",
            **(
                {
                    "base_doc_ids": base_snapshot.document_offsets,
                    "base_offsets": base_snapshot.document_offsets,
                    "base_metadata": base_snapshot.document_metadata,
                }
                if base_snapshot is not None
                else {}
            ),
        )
        empty_forward = DeltaForwardIndex(generation_id, ForwardIndex())
        empty_inverted = DeltaInvertedIndex(generation_id, InvertedIndex())
        return cls(
            base_root=root,
            generation_id=generation_id,
            generation_directory=None,
            parent_generation=None,
            base_lexicon=base_lexicon,
            delta_lexicon=delta_lexicon,
            base_df_delta=base_df_delta,
            combined_lexicon=combined,
            document_store=store,
            delta_forward_index=empty_forward,
            delta_inverted_index=empty_inverted,
            delta_barrels=None,
        )

    @classmethod
    def load(
        cls,
        base_root: str | os.PathLike[str],
        generation_directory: str | os.PathLike[str],
        *,
        generation_id: str,
        parent_generation: "DeltaGenerationSnapshot",
    ) -> "DeltaGenerationSnapshot":
        root = Path(base_root).resolve()
        directory = Path(generation_directory).resolve()
        generation_id = _generation_id(generation_id)
        if root != parent_generation.base_root:
            raise ValueError("selected parent generation belongs to a different base root")
        manifest = _read_generation_manifest(
            directory,
            generation_id=generation_id,
            parent_generation_id=parent_generation.generation_id,
        )
        _verify_manifest_artifacts(directory, manifest)
        base_lexicon = parent_generation.base_lexicon
        lexicon_directory = directory / DELTA_LEXICON_REL_PATH
        combined = CombinedLexicon.load(
            base_lexicon,
            lexicon_directory,
            generation_id=generation_id,
        )
        delta_lexicon = DeltaLexicon.load(
            lexicon_directory / DELTA_LEXICON_FILENAME,
            expected_generation_id=generation_id,
        )
        base_df_delta = BaseTermDfDelta.load(
            lexicon_directory / BASE_DF_DELTA_FILENAME,
            expected_generation_id=generation_id,
        )
        _validate_parent_lexicon(parent_generation.combined_lexicon, combined)

        current_documents = _read_delta_documents(directory / DELTA_DOCUMENTS_REL_PATH)
        store = DeltaDocumentStore(
            root / "data" / "processed" / "documents.jsonl",
            parent=parent_generation.document_store,
            generation_id=generation_id,
            generation_documents=current_documents,
        )
        forward = DeltaForwardIndex(
            generation_id,
            ForwardIndex.load(directory, combined),
        )
        if forward.index.doc_ids() != sorted(row["doc_id"] for row in current_documents):
            raise ValueError("delta Forward Index document IDs do not match delta documents")
        inverted = DeltaInvertedIndex.load(
            directory,
            expected_generation_id=generation_id,
            forward=forward,
            lexicon=combined,
        )
        _validate_forward_documents(forward, current_documents, combined)
        _validate_cumulative_lexicon(
            base_lexicon,
            delta_lexicon,
            base_df_delta,
            store.all_delta_documents,
            generation_id,
        )
        barrels = DeltaBarrelStore(
            directory,
            expected_generation_id=generation_id,
            lexicon=combined,
        )
        barrels.validate_against_inverted(inverted.index)
        return cls(
            base_root=root,
            generation_id=generation_id,
            generation_directory=directory,
            parent_generation=parent_generation,
            base_lexicon=base_lexicon,
            delta_lexicon=delta_lexicon,
            base_df_delta=base_df_delta,
            combined_lexicon=combined,
            document_store=store,
            delta_forward_index=forward,
            delta_inverted_index=inverted,
            delta_barrels=barrels,
        )

    @property
    def delta_documents(self) -> tuple[dict[str, Any], ...]:
        return self.document_store.generation_documents

    @property
    def all_delta_documents(self) -> tuple[dict[str, Any], ...]:
        return self.document_store.all_delta_documents

    def load_delta_postings(self, term_ids: Iterable[int]) -> dict[int, dict[str, Any]]:
        """Merge postings for requested terms across this selected generation chain."""
        requested = sorted(set(term_ids))
        for term_id in requested:
            _positive_id(term_id, "term_id")
        merged: dict[int, list[dict[str, int]]] = {term_id: [] for term_id in requested}
        chain: list[DeltaGenerationSnapshot] = []
        current: DeltaGenerationSnapshot | None = self
        while current is not None:
            chain.append(current)
            current = current.parent_generation
        for generation in reversed(chain):
            if generation.delta_barrels is None:
                continue
            records = generation.delta_barrels.load_for_terms(
                requested,
                expected_generation_id=generation.generation_id,
            )
            for term_id, record in records.items():
                merged[term_id].extend(dict(posting) for posting in record["postings"])
        result: dict[int, dict[str, Any]] = {}
        for term_id, postings in merged.items():
            postings.sort(key=lambda posting: posting["doc_id"])
            ids = [posting["doc_id"] for posting in postings]
            if len(ids) != len(set(ids)):
                raise ValueError(f"duplicate delta posting for term ID {term_id}")
            if postings:
                result[term_id] = {
                    "term_id": term_id,
                    "df": len(postings),
                    "postings": postings,
                }
        return result


class DeltaIndexBuilder:
    """Build and cross-validate one unpublished dynamic-index generation."""

    def __init__(self, *, barrel_capacity: int = DEFAULT_DELTA_BARREL_CAPACITY) -> None:
        if not _is_int(barrel_capacity) or barrel_capacity <= 0:
            raise ValueError("barrel_capacity must be a positive integer")
        self.barrel_capacity = barrel_capacity

    def build(
        self,
        documents: Iterable[Document | Mapping[str, Any]],
        *,
        reserved_term_ids: Mapping[str, int],
        parent_generation: DeltaGenerationSnapshot,
        generation_id: str,
        output_staging_directory: str | os.PathLike[str],
    ) -> DeltaGenerationSnapshot:
        """Build a child snapshot in a new directory without publishing it.

        The requested staging directory is the completed generation root. A
        temporary sibling is fully built and validated first, then atomically
        renamed into place. The parent delta index files remain untouched.
        """
        generation_id = _generation_id(generation_id)
        if not isinstance(parent_generation, DeltaGenerationSnapshot):
            raise TypeError("parent_generation must be a DeltaGenerationSnapshot")
        if generation_id == parent_generation.generation_id:
            raise ValueError("generation_id must differ from the selected parent")
        target = Path(output_staging_directory).resolve()
        if target.exists():
            raise FileExistsError(f"staging generation already exists: {target}")
        protected_paths = (
            parent_generation.base_root / "indexes",
            parent_generation.base_root / "data" / "processed",
        )
        for protected in protected_paths:
            if target == protected or protected in target.parents:
                raise ValueError("staging generation cannot be placed inside immutable base artifacts")
        if parent_generation.generation_directory is not None:
            parent_directory = parent_generation.generation_directory.resolve()
            if target == parent_directory or parent_directory in target.parents:
                raise ValueError("staging directory cannot replace or modify the parent generation")
        prepared_documents = [_canonical_document(document) for document in documents]
        if not prepared_documents:
            raise ValueError("at least one document is required to build a generation")
        parent_ids = set(parent_generation.document_store.doc_ids())
        seen_batch_ids: set[int] = set()
        for document in prepared_documents:
            doc_id = document["doc_id"]
            if doc_id in parent_ids:
                raise ValueError(f"document ID {doc_id} conflicts with existing documents")
            if doc_id in seen_batch_ids:
                raise ValueError(f"duplicate document ID {doc_id} in input batch")
            seen_batch_ids.add(doc_id)
        prepared_documents.sort(key=lambda row: row["doc_id"])
        term_reservations = self._validate_term_reservations(
            reserved_term_ids,
            parent_generation.combined_lexicon,
        )

        all_delta_documents = list(parent_generation.all_delta_documents)
        all_delta_documents.extend(prepared_documents)
        all_delta_documents.sort(key=lambda row: row["doc_id"])
        term_ids_by_doc, id_to_term = self._resolve_document_terms(
            all_delta_documents,
            parent_generation.combined_lexicon,
            term_reservations,
        )
        maximum_base_id = max(parent_generation.base_lexicon.id_to_term, default=0)
        dynamic_frequencies: Counter[int] = Counter()
        for term_ids in term_ids_by_doc.values():
            dynamic_frequencies.update(term_id for term_id in term_ids if term_id > maximum_base_id)
        delta_terms = [
            DeltaLexiconTerm(
                term_id=term_id,
                term=id_to_term[term_id],
                document_frequency=dynamic_frequencies[term_id],
            )
            for term_id in sorted(id_to_term)
            if term_id > maximum_base_id
        ]
        delta_lexicon = DeltaLexicon(generation_id, delta_terms)
        base_df_rows = BaseTermDfDelta.from_document_terms(
            generation_id,
            (
                (doc_id, sorted(term_id for term_id in term_ids if term_id <= maximum_base_id))
                for doc_id, term_ids in sorted(term_ids_by_doc.items())
            ),
        )
        combined = CombinedLexicon(
            parent_generation.base_lexicon,
            delta_lexicon,
            base_df_rows,
            generation_id=generation_id,
        )

        forward_index = ForwardIndex.build(prepared_documents, combined)
        forward = DeltaForwardIndex(generation_id, forward_index)
        forward_records = _forward_records(forward_index)
        inverted_index = InvertedIndex()
        inverted_index.build_from_forward_records(forward_records)
        inverted = DeltaInvertedIndex(generation_id, inverted_index)
        inverted.validate_against_forward(forward, combined)
        _validate_forward_documents(forward, prepared_documents, combined)

        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(f".{target.name}.stage-{uuid.uuid4().hex}")
        temporary.mkdir()
        try:
            _write_documents(temporary / DELTA_DOCUMENTS_REL_PATH, prepared_documents)
            forward.save(temporary)
            inverted.save(temporary)
            lexicon_directory = temporary / DELTA_LEXICON_REL_PATH
            delta_lexicon.save(lexicon_directory / DELTA_LEXICON_FILENAME)
            base_df_rows.save(lexicon_directory / BASE_DF_DELTA_FILENAME)
            barrels = DeltaBarrelStore.write(
                temporary,
                generation_id,
                inverted_index,
                combined,
                barrel_capacity=self.barrel_capacity,
            )
            barrels.validate_against_inverted(inverted_index)
            _write_generation_manifest(
                temporary,
                generation_id=generation_id,
                parent_generation_id=parent_generation.generation_id,
            )
            # Full read-back validation catches schema, checksums and cross-file
            # disagreement before an artifact is returned to the caller.
            DeltaGenerationSnapshot.load(
                parent_generation.base_root,
                temporary,
                generation_id=generation_id,
                parent_generation=parent_generation,
            )
            os.replace(temporary, target)
            return DeltaGenerationSnapshot.load(
                parent_generation.base_root,
                target,
                generation_id=generation_id,
                parent_generation=parent_generation,
            )
        except BaseException:
            shutil.rmtree(temporary, ignore_errors=True)
            raise

    @staticmethod
    def _validate_term_reservations(
        reservations: Mapping[str, int],
        parent_lexicon: CombinedLexicon,
    ) -> dict[str, int]:
        if not isinstance(reservations, Mapping):
            raise TypeError("reserved_term_ids must be a mapping from terms to IDs")
        normalized: dict[str, int] = {}
        ids_to_terms: dict[int, str] = {}
        maximum_base_id = max(
            parent_lexicon.base_lexicon.id_to_term, default=0
        )
        for raw_term, term_id in reservations.items():
            if not isinstance(raw_term, str):
                raise ValueError("reserved term keys must be strings")
            term = normalize_text(raw_term).strip()
            if not term:
                raise ValueError("reserved terms must be non-empty normalized terms")
            _positive_id(term_id, f"reserved term ID for {term!r}")
            existing_id = parent_lexicon.get_term_id(term)
            if existing_id is not None:
                if existing_id != term_id:
                    raise ValueError(f"reserved ID for existing term {term!r} conflicts")
            elif term_id <= maximum_base_id:
                raise ValueError(f"new term {term!r} must have an ID above the base Lexicon")
            published_term = parent_lexicon.get_term(term_id)
            if published_term is not None and published_term != term:
                raise ValueError(
                    f"reserved term ID {term_id} is already published for {published_term!r}"
                )
            previous_term = ids_to_terms.get(term_id)
            if previous_term is not None and previous_term != term:
                raise ValueError(
                    f"reserved term ID {term_id} is assigned to both {previous_term!r} and {term!r}"
                )
            if term in normalized and normalized[term] != term_id:
                raise ValueError(f"term {term!r} has conflicting reserved IDs")
            normalized[term] = term_id
            ids_to_terms[term_id] = term
        return normalized

    @staticmethod
    def _resolve_document_terms(
        documents: Sequence[Mapping[str, Any]],
        parent_lexicon: CombinedLexicon,
        reservations: Mapping[str, int],
    ) -> tuple[dict[int, set[int]], dict[int, str]]:
        term_ids_by_doc: dict[int, set[int]] = {}
        id_to_term = {
            term_id: term
            for term, _df in parent_lexicon.iter_terms()
            if (term_id := parent_lexicon.get_term_id(term)) is not None
        }
        for document in documents:
            doc_id = document["doc_id"]
            distinct_ids: set[int] = set()
            for field in ("title_tokens", "body_tokens", "tag_tokens"):
                for raw_term in document[field]:
                    term = normalize_text(raw_term).strip()
                    if not term:
                        continue
                    term_id = parent_lexicon.get_term_id(term)
                    if term_id is None:
                        term_id = reservations.get(term)
                        if term_id is None:
                            raise ValueError(
                                f"term {term!r} in doc_id {doc_id} has no Task 2 reservation"
                            )
                    prior = id_to_term.get(term_id)
                    if prior is not None and prior != term:
                        raise ValueError(
                            f"term ID {term_id} conflicts between {prior!r} and {term!r}"
                        )
                    id_to_term[term_id] = term
                    distinct_ids.add(term_id)
            term_ids_by_doc[doc_id] = distinct_ids
        return term_ids_by_doc, id_to_term


def _forward_records(index: ForwardIndex) -> list[dict[str, Any]]:
    return [
        {
            "doc_id": doc_id,
            "terms": [entry.to_dict() for entry in entries],
        }
        for doc_id, entries in index.iter_documents()
    ]


def _validate_forward_documents(
    forward: DeltaForwardIndex,
    documents: Sequence[Mapping[str, Any]],
    lexicon: LexiconReader,
) -> None:
    expected = ForwardIndex.build(documents, lexicon)
    actual_records = _forward_records(forward.index)
    expected_records = _forward_records(expected)
    if actual_records != expected_records:
        raise ValueError("Forward Index does not match processed document token fields")


def _validate_parent_lexicon(parent: CombinedLexicon, child: CombinedLexicon) -> None:
    for term, df in parent.iter_terms():
        parent_id = parent.get_term_id(term)
        if child.get_term_id(term) != parent_id:
            raise ValueError(f"generation changed existing term ID for {term!r}")
        child_df = child.get_document_frequency(parent_id)
        if child_df is None or child_df < df:
            raise ValueError(f"generation decreased document frequency for {term!r}")


def _validate_cumulative_lexicon(
    base_lexicon: Lexicon,
    delta_lexicon: DeltaLexicon,
    base_df_delta: BaseTermDfDelta,
    documents: Sequence[Mapping[str, Any]],
    generation_id: str,
) -> None:
    combined = CombinedLexicon(
        base_lexicon,
        delta_lexicon,
        base_df_delta,
        generation_id=generation_id,
    )
    expected_df: Counter[int] = Counter()
    dynamic_terms: dict[int, str] = {}
    base_terms = set(base_lexicon.id_to_term)
    for document in documents:
        seen: set[int] = set()
        for field in ("title_tokens", "body_tokens", "tag_tokens"):
            for token in document[field]:
                if not normalize_text(token).strip():
                    continue
                term_id = combined.get_term_id(token)
                if term_id is None:
                    raise ValueError(f"document term {token!r} is absent from combined Lexicon")
                seen.add(term_id)
        expected_df.update(seen)
    actual_base = dict(base_df_delta.increments)
    expected_base = {
        term_id: count for term_id, count in expected_df.items() if term_id in base_terms
    }
    if actual_base != expected_base:
        raise ValueError("base-term DF contribution data does not match delta documents")
    for record in delta_lexicon.records:
        if expected_df.get(record.term_id, 0) != record.document_frequency:
            raise ValueError(
                f"delta Lexicon DF mismatch for term ID {record.term_id}"
            )
        dynamic_terms[record.term_id] = record.term
    expected_dynamic_ids = {
        term_id for term_id in expected_df if term_id not in base_terms
    }
    if set(dynamic_terms) != expected_dynamic_ids:
        raise ValueError("delta Lexicon terms do not match terms in delta documents")
    for term_id, term in dynamic_terms.items():
        if combined.get_term(term_id) != term:
            raise ValueError(f"combined Lexicon has an inconsistent term ID {term_id}")


def _write_generation_manifest(
    directory: Path,
    *,
    generation_id: str,
    parent_generation_id: str,
) -> Path:
    files = sorted(
        (path for path in directory.rglob("*") if path.is_file()),
        key=lambda path: path.relative_to(directory).as_posix(),
    )
    artifacts = [
        {
            "path": path.relative_to(directory).as_posix(),
            "size": path.stat().st_size,
            "sha256": _sha256_file(path),
        }
        for path in files
    ]
    manifest = {
        "format": GENERATION_FORMAT,
        "version": GENERATION_FORMAT_VERSION,
        "generation_id": generation_id,
        "parent_generation_id": parent_generation_id,
        "artifacts": artifacts,
    }
    manifest_path = directory / GENERATION_MANIFEST_FILENAME
    _atomic_write_json(manifest_path, manifest)
    return manifest_path


def _read_generation_manifest(
    directory: Path,
    *,
    generation_id: str,
    parent_generation_id: str | None = None,
) -> dict[str, Any]:
    manifest_path = directory / GENERATION_MANIFEST_FILENAME
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ValueError(f"generation manifest missing: {manifest_path}") from None
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError(f"invalid generation manifest: {error}") from error
    fields = {
        "format",
        "version",
        "generation_id",
        "parent_generation_id",
        "artifacts",
    }
    if not isinstance(manifest, dict) or set(manifest) != fields:
        raise ValueError("malformed generation manifest")
    if (
        manifest["format"] != GENERATION_FORMAT
        or isinstance(manifest["version"], bool)
        or not isinstance(manifest["version"], int)
        or manifest["version"] != GENERATION_FORMAT_VERSION
    ):
        raise ValueError("unsupported generation manifest format")
    if manifest["generation_id"] != generation_id:
        raise ValueError("generation manifest ID does not match selected generation")
    if parent_generation_id is not None and manifest["parent_generation_id"] != parent_generation_id:
        raise ValueError("generation manifest does not reference the selected parent")
    if not isinstance(manifest["artifacts"], list):
        raise ValueError("generation manifest artifacts must be a list")
    return manifest


def _verify_manifest_artifacts(directory: Path, manifest: Mapping[str, Any]) -> None:
    entries: dict[str, dict[str, Any]] = {}
    for item in manifest["artifacts"]:
        if not isinstance(item, dict) or set(item) != {"path", "size", "sha256"}:
            raise ValueError("malformed generation artifact entry")
        relative = item["path"]
        pure = PurePosixPath(relative) if isinstance(relative, str) else None
        if pure is None or pure.is_absolute() or ".." in pure.parts:
            raise ValueError("generation artifact path must be relative and safe")
        if relative in entries:
            raise ValueError(f"duplicate generation artifact path {relative!r}")
        size, digest = item["size"], item["sha256"]
        if not _is_int(size) or size < 0:
            raise ValueError("generation artifact size must be non-negative")
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError("generation artifact sha256 is invalid")
        path = directory.joinpath(*pure.parts)
        if not path.is_file() or path.stat().st_size != size or _sha256_file(path) != digest:
            raise ValueError(f"generation artifact missing or corrupt: {relative}")
        entries[relative] = item
    actual = {
        path.relative_to(directory).as_posix()
        for path in directory.rglob("*")
        if path.is_file() and path.name != GENERATION_MANIFEST_FILENAME
    }
    if actual != set(entries):
        raise ValueError(
            f"generation artifact set differs from manifest; "
            f"unlisted={sorted(actual - set(entries))}, missing={sorted(set(entries) - actual)}"
        )
    required = {
        DELTA_DOCUMENTS_REL_PATH.as_posix(),
        DELTA_FORWARD_REL_PATH.as_posix(),
        DELTA_INVERTED_REL_PATH.as_posix(),
        (DELTA_LEXICON_REL_PATH / DELTA_LEXICON_FILENAME).as_posix(),
        (DELTA_LEXICON_REL_PATH / BASE_DF_DELTA_FILENAME).as_posix(),
        (Path("indexes/barrels") / DELTA_BARREL_METADATA_FILENAME).as_posix(),
    }
    if not required.issubset(entries):
        raise ValueError(f"generation is incomplete; missing {sorted(required - set(entries))}")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _atomic_write_json(path: Path, value: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    try:
        with temporary.open("w", encoding="utf-8", newline="\n") as target:
            json.dump(value, target, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            target.write("\n")
            target.flush()
            os.fsync(target.fileno())
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
