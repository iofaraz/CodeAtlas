"""Semantic retrieval: exact cosine similarity over every document vector."""
from __future__ import annotations

import logging

from ..query.query_processor import QueryProcessor
from ..search.models import SearchResult
from .document_embeddings import TEXT_PREPARATION, prepare_text
from .document_store import DocumentStore
from .embedding_model import EmbeddingModel
from .embedding_storage import EmbeddingIndex, EmbeddingStorageError
from .models import SemanticSearchResult
from .similarity import top_k, unit_vector

logger = logging.getLogger(__name__)


def validate_limit(limit: int) -> None:
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
        raise ValueError("limit must be a positive integer")


class SemanticRetriever:
    def __init__(
        self,
        index: EmbeddingIndex,
        model: EmbeddingModel,
        processor: QueryProcessor,
        documents: DocumentStore,
    ) -> None:
        expected = (model.name, model.version, model.dimension)
        found = tuple(index.metadata[k] for k in ("model_name", "model_version", "dimension"))
        if expected != found:
            raise EmbeddingStorageError(
                f"index was built with {found}, but the query model is {expected}; rebuild it"
            )
        if index.metadata.get("text_preparation") != TEXT_PREPARATION:
            raise EmbeddingStorageError("text preparation changed since the build; rebuild")
        self._index = index
        self._model = model
        self._processor = processor
        self._documents = documents
        # Zero vectors have no direction, so they can never be a match.
        usable = index.matrix.any(axis=1)
        all_usable = bool(usable.all())
        self._doc_ids = index.doc_ids if all_usable else index.doc_ids[usable]
        self._matrix = index.matrix if all_usable else index.matrix[usable]

    def _fetch(self, doc_ids: list[int]) -> dict[int, dict]:
        """Accept the Phase 5 store (list of documents) or a doc_id mapping."""
        found = self._documents.get_many(doc_ids)
        if isinstance(found, dict):
            return found
        return {document["doc_id"]: document for document in found}

    def search(self, query: str, limit: int = 10) -> list[SearchResult]:
        if not isinstance(query, str):
            raise ValueError("query must be a string")
        validate_limit(limit)
        # A query with no keyword tokens is empty here too, as in Phase 5.
        if not self._processor.process(query).tokens or self._doc_ids.size == 0:
            return []
        vector = unit_vector(self._model.embed_query(prepare_text(query)), self._model.dimension)
        if vector is None:
            return []
        scores = (self._matrix @ vector).clip(-1.0, 1.0)

        results: list[SearchResult] = []
        checked, wanted = 0, limit
        while len(results) < limit and checked < self._doc_ids.size:
            ranked = top_k(self._doc_ids, scores, wanted)
            batch = ranked[checked:]
            found = self._fetch([doc_id for doc_id, _ in batch])
            for doc_id, score in batch:
                document = found.get(doc_id)
                if document is None:
                    logger.warning("embedding for unknown doc_id %d skipped", doc_id)
                    continue
                results.append(
                    SemanticSearchResult(
                        doc_id=doc_id,
                        score=score,
                        title=document.get("title", ""),
                        body=document.get("body", ""),
                        tags=list(document.get("tags", [])),
                        source="semantic",
                    )
                )
                if len(results) == limit:
                    break
            checked, wanted = len(ranked), wanted * 2
        return results
