"""Read-only lookup store for processed document JSONL records."""

import json
import os
from pathlib import Path
from typing import Any, Iterable


class DocumentStore:
    """Load documents from JSONL and provide lookup by positive document ID."""

    def __init__(self, documents_path: str | os.PathLike[str]) -> None:
        """Load a documents JSONL file, preserving each record as decoded."""
        self._path = Path(documents_path)
        self._documents: dict[int, dict[str, Any]] = {}
        self._load()

    def _load(self) -> None:
        try:
            with self._path.open("r", encoding="utf-8") as source:
                for line_number, line in enumerate(source, start=1):
                    if not line.strip():
                        continue
                    try:
                        document = json.loads(line)
                    except json.JSONDecodeError as exc:
                        raise ValueError(
                            f"{self._path}:{line_number}: malformed JSON ({exc.msg})"
                        ) from exc

                    if not isinstance(document, dict):
                        raise ValueError(
                            f"{self._path}:{line_number}: JSON record must be an object"
                        )

                    doc_id = document.get("doc_id")
                    if isinstance(doc_id, bool) or not isinstance(doc_id, int):
                        raise ValueError(
                            f"{self._path}:{line_number}: doc_id must be an integer"
                        )
                    if doc_id <= 0:
                        raise ValueError(
                            f"{self._path}:{line_number}: doc_id must be a positive integer"
                        )
                    if doc_id in self._documents:
                        raise ValueError(
                            f"{self._path}:{line_number}: duplicate doc_id {doc_id}"
                        )
                    self._documents[doc_id] = document
        except FileNotFoundError as exc:
            raise FileNotFoundError(
                f"Documents JSONL file not found: {self._path}"
            ) from exc
        except (OSError, UnicodeDecodeError) as exc:
            raise OSError(
                f"Cannot read documents JSONL file {self._path}: {exc}"
            ) from exc

    @staticmethod
    def _validate_lookup_id(doc_id: int) -> None:
        if isinstance(doc_id, bool) or not isinstance(doc_id, int):
            raise ValueError("doc_id must be an integer")
        if doc_id <= 0:
            raise ValueError("doc_id must be a positive integer")

    def get(self, doc_id: int) -> dict[str, Any] | None:
        """Return the document with ``doc_id``, or None if it is not present."""
        self._validate_lookup_id(doc_id)
        return self._documents.get(doc_id)

    def get_many(self, doc_ids: Iterable[int]) -> list[dict[str, Any]]:
        """Return existing documents in requested order, without duplicates."""
        if isinstance(doc_ids, (str, bytes)):
            raise TypeError("doc_ids must be an iterable of positive integers")
        try:
            iterator = iter(doc_ids)
        except TypeError as exc:
            raise TypeError(
                "doc_ids must be an iterable of positive integers"
            ) from exc

        documents = []
        seen_ids = set()
        for doc_id in iterator:
            self._validate_lookup_id(doc_id)
            if doc_id in seen_ids:
                continue
            seen_ids.add(doc_id)
            document = self._documents.get(doc_id)
            if document is not None:
                documents.append(document)
        return documents

    @property
    def document_count(self) -> int:
        """Return the number of loaded documents."""
        return len(self._documents)
