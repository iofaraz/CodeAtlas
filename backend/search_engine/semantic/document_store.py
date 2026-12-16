"""Read processed documents (JSONL) by doc_id without keeping their text in memory."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Iterable, Iterator, Protocol


class DocumentStore(Protocol):
    def get_many(self, doc_ids: Iterable[int]) -> dict[int, dict]:
        """Map each known doc_id to a dict with 'title', 'body' and 'tags'."""


def iter_documents(path: str | Path) -> Iterator[tuple[int, dict]]:
    """Yield (byte_offset, document) for each non-blank line.

    This is the only place that knows the Phase 2 field names:
    doc_id, title, body, tags. Adapt it here if they differ.
    """
    offset = 0
    with Path(path).open("rb") as handle:
        for number, line in enumerate(handle, start=1):
            if line.strip():
                try:
                    document = json.loads(line)
                    doc_id = document["doc_id"]
                except (ValueError, KeyError, TypeError) as error:
                    raise ValueError(f"invalid document on line {number}: {error!r}") from error
                if not isinstance(doc_id, int) or isinstance(doc_id, bool) or doc_id <= 0:
                    raise ValueError(f"invalid doc_id on line {number}")
                if not isinstance(document.get("title", ""), str) or not isinstance(
                    document.get("body", ""), str
                ):
                    raise ValueError(f"title and body must be strings (line {number})")
                if not isinstance(document.get("tags", []), list):
                    raise ValueError(f"tags must be a list (line {number})")
                yield offset, document
            offset += len(line)


class JsonlDocumentStore:
    """Keeps only doc_id -> byte offset; one pass at start-up, then seeks."""

    def __init__(self, path: str | Path) -> None:
        self._path = Path(path)
        self._offsets: dict[int, int] = {}
        for offset, document in iter_documents(self._path):
            if document["doc_id"] in self._offsets:
                raise ValueError(f"duplicate doc_id {document['doc_id']}")
            self._offsets[document["doc_id"]] = offset

    def get_many(self, doc_ids: Iterable[int]) -> dict[int, dict]:
        found: dict[int, dict] = {}
        with self._path.open("rb") as handle:
            for doc_id in doc_ids:
                if doc_id in self._offsets:
                    handle.seek(self._offsets[doc_id])
                    document = json.loads(handle.readline())
                    # Older processed corpora predate attribution fields, but
                    # every base record is a Computer Science Stack Exchange
                    # question, so its canonical URL is recoverable from Id.
                    document.setdefault(
                        "source_url",
                        f"https://cs.stackexchange.com/questions/{doc_id}",
                    )
                    document.setdefault("author_profile_url", None)
                    found[doc_id] = document
        return found
