"""Hydrate ranked document IDs with stored document fields."""

from typing import Any

from collections.abc import Mapping
from .models import SearchResult
from .ranker import RankedDocument


class HydrationError(ValueError):
    """Base exception for result hydration failures."""


class MissingDocumentError(HydrationError):
    """A ranked document ID was not present in the DocumentStore."""

    def __init__(self, doc_id: int) -> None:
        self.doc_id = doc_id
        super().__init__(f"ranked document {doc_id} is missing from the DocumentStore")


class MalformedDocumentError(HydrationError):
    """A stored document is missing or has invalid hydration fields."""


class ResultHydrator:
    """Combine ranked scores with fields from a DocumentStore."""

    def hydrate(
        self,
        ranked_documents: list[RankedDocument],
        document_store,
    ) -> list[SearchResult]:
        """Return hydrated results in the same order as the ranked documents."""
        if not isinstance(ranked_documents, list):
            raise TypeError("ranked_documents must be a list of RankedDocument instances")
        if any(not isinstance(document, RankedDocument) for document in ranked_documents):
            raise TypeError(
                "ranked_documents must contain only RankedDocument instances"
            )
        get_many = getattr(document_store, "get_many", None)
        if not callable(get_many):
            raise TypeError("document_store must provide get_many")
        if not ranked_documents:
            return []

        for ranked in ranked_documents:
            if isinstance(ranked.doc_id, bool) or not isinstance(ranked.doc_id, int):
                raise TypeError("ranked document doc_id must be an integer")
            if ranked.doc_id <= 0:
                raise ValueError("ranked document doc_id must be a positive integer")

        documents_by_id = {}
        fetched = document_store.get_many(
            [ranked.doc_id for ranked in ranked_documents]
        )
        if isinstance(fetched, Mapping):
            documents = list(fetched.values())
        elif isinstance(fetched, list):
            documents = fetched
        else:
            raise MalformedDocumentError(
                "DocumentStore.get_many must return a mapping or list"
            )
        for document in documents:
            if not isinstance(document, dict):
                raise MalformedDocumentError(
                    "DocumentStore returned a document that is not an object"
                )
            doc_id = self._required_document_id(document)
            if doc_id in documents_by_id:
                raise MalformedDocumentError(
                    f"DocumentStore returned duplicate document ID {doc_id}"
                )
            documents_by_id[doc_id] = document

        results = []
        for ranked in ranked_documents:
            document = documents_by_id.get(ranked.doc_id)
            if document is None:
                raise MissingDocumentError(ranked.doc_id)

            title = self._required_string(document, "title", ranked.doc_id)
            body = self._required_string(document, "body", ranked.doc_id)
            tags = document.get("tags")
            if "tags" not in document:
                raise MalformedDocumentError(
                    f"document {ranked.doc_id} is missing required field 'tags'"
                )
            if not isinstance(tags, list) or any(
                not isinstance(tag, str) for tag in tags
            ):
                raise MalformedDocumentError(
                    f"document {ranked.doc_id} field 'tags' must be a list of strings"
                )

            results.append(
                SearchResult(
                    doc_id=ranked.doc_id,
                    score=ranked.score,
                    title=title,
                    body=body,
                    tags=list(tags),
                    source_url=document.get("source_url"),
                    author_display_name=document.get("author_display_name"),
                    author_profile_url=document.get("author_profile_url"),
                )
            )
        return results

    @staticmethod
    def _required_document_id(document: dict[str, Any]) -> int:
        if "doc_id" not in document:
            raise MalformedDocumentError(
                "document is missing required field 'doc_id'"
            )
        doc_id = document["doc_id"]
        if isinstance(doc_id, bool) or not isinstance(doc_id, int):
            raise MalformedDocumentError(
                "document field 'doc_id' must be an integer"
            )
        if doc_id <= 0:
            raise MalformedDocumentError(
                "document field 'doc_id' must be a positive integer"
            )
        return doc_id

    @staticmethod
    def _required_string(
        document: dict[str, Any], field: str, doc_id: int
    ) -> str:
        if field not in document:
            raise MalformedDocumentError(
                f"document {doc_id} is missing required field {field!r}"
            )
        value = document[field]
        if not isinstance(value, str):
            raise MalformedDocumentError(
                f"document {doc_id} field {field!r} must be a string"
            )
        return value
