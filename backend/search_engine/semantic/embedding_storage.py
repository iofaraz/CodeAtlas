"""Embedding files: ``document_embeddings.jsonl`` and ``embedding_metadata.json``."""
from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import numpy as np

from .similarity import unit_vector

FORMAT_VERSION = 1
EMBEDDINGS_FILE = "document_embeddings.jsonl"
METADATA_FILE = "embedding_metadata.json"


class EmbeddingStorageError(RuntimeError):
    """Embedding files are missing, damaged or incompatible."""


@dataclass(frozen=True)
class EmbeddingIndex:
    """All document vectors in memory.

    Intentionally materialized: one float32 matrix, 4 * N * dimension bytes.
    Rows are unit length (all zeros for a zero vector).
    """

    doc_ids: np.ndarray
    matrix: np.ndarray
    metadata: dict

    def __len__(self) -> int:
        return int(self.doc_ids.size)


def _is_doc_id(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def save_embeddings(
    directory: str | Path,
    records: Iterable[tuple[int, np.ndarray]],
    *,
    model_name: str,
    model_version: str,
    dimension: int,
    extra: dict | None = None,
) -> int:
    """Stream (doc_id, vector) records to disk and return how many were written.

    Files are written under temporary names and renamed at the end, so a failed
    build leaves any previous index untouched.
    """
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    data_tmp = directory / (EMBEDDINGS_FILE + ".tmp")
    meta_tmp = directory / (METADATA_FILE + ".tmp")
    seen: set[int] = set()
    digest = hashlib.sha256()
    try:
        with data_tmp.open("wb") as handle:
            for doc_id, vector in records:
                if not _is_doc_id(doc_id):
                    raise ValueError(f"doc_id must be a positive integer, got {doc_id!r}")
                if doc_id in seen:
                    raise ValueError(f"duplicate doc_id {doc_id}")
                seen.add(doc_id)
                array = np.asarray(vector, dtype=np.float32)
                unit_vector(array, dimension)  # validates shape and finiteness
                line = (json.dumps({"doc_id": doc_id, "vector": array.tolist()}) + "\n").encode()
                digest.update(line)
                handle.write(line)
        metadata = {
            **(extra or {}),
            "format_version": FORMAT_VERSION,
            "model_name": model_name,
            "model_version": model_version,
            "dimension": dimension,
            "count": len(seen),
            "sha256": digest.hexdigest(),
        }
        meta_tmp.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
        os.replace(data_tmp, directory / EMBEDDINGS_FILE)
        os.replace(meta_tmp, directory / METADATA_FILE)
    finally:
        data_tmp.unlink(missing_ok=True)
        meta_tmp.unlink(missing_ok=True)
    return len(seen)


def load_metadata(directory: str | Path) -> dict:
    path = Path(directory) / METADATA_FILE
    try:
        metadata = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise EmbeddingStorageError(f"{METADATA_FILE} not found; build the embeddings first") from error
    except ValueError as error:
        raise EmbeddingStorageError(f"{METADATA_FILE} is not valid JSON") from error
    if not isinstance(metadata, dict) or metadata.get("format_version") != FORMAT_VERSION:
        raise EmbeddingStorageError("unsupported embedding format version")
    for key in ("model_name", "model_version", "dimension", "count", "sha256"):
        if key not in metadata:
            raise EmbeddingStorageError(f"metadata is missing '{key}'")
    dimension, count = metadata["dimension"], metadata["count"]
    if not isinstance(dimension, int) or dimension <= 0 or not isinstance(count, int) or count < 0:
        raise EmbeddingStorageError("metadata has an invalid dimension or count")
    return metadata


def load_embeddings(directory: str | Path) -> EmbeddingIndex:
    """Read and validate an index, filling a preallocated matrix line by line."""
    metadata = load_metadata(directory)
    count, dimension = metadata["count"], metadata["dimension"]
    doc_ids = np.zeros(count, dtype=np.int64)
    matrix = np.zeros((count, dimension), dtype=np.float32)
    digest = hashlib.sha256()
    seen: set[int] = set()
    row = 0
    try:
        with (Path(directory) / EMBEDDINGS_FILE).open("rb") as handle:
            for number, line in enumerate(handle, start=1):
                digest.update(line)
                if row >= count:
                    raise EmbeddingStorageError("more records than metadata declares")
                try:
                    record = json.loads(line)
                    doc_id = record["doc_id"]
                    unit = unit_vector(record["vector"], dimension)
                except (ValueError, KeyError, TypeError) as error:
                    raise EmbeddingStorageError(f"invalid record on line {number}: {error}") from error
                if not _is_doc_id(doc_id) or doc_id in seen:
                    raise EmbeddingStorageError(f"invalid or duplicate doc_id on line {number}")
                seen.add(doc_id)
                doc_ids[row] = doc_id
                if unit is not None:
                    matrix[row] = unit
                row += 1
    except FileNotFoundError as error:
        raise EmbeddingStorageError(f"{EMBEDDINGS_FILE} not found") from error
    if row != count:
        raise EmbeddingStorageError(f"expected {count} records, found {row}")
    if digest.hexdigest() != metadata["sha256"]:
        raise EmbeddingStorageError("embedding file does not match its metadata checksum")
    return EmbeddingIndex(doc_ids, matrix, metadata)
