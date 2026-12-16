"""Semantic retrieval: exact cosine similarity over every document vector."""
from __future__ import annotations

import logging

import numpy as np

from ..query.query_processor import QueryProcessor
from ..search.models import SearchResult
from .document_embeddings import TEXT_PREPARATION, prepare_text
from .document_store import DocumentStore
from .embedding_model import EmbeddingModel
from .embedding_storage import EmbeddingIndex, EmbeddingStorageError
from .models import SemanticSearchResult
from .coverage import SemanticCoverage
from .similarity import top_k, unit_vector

logger = logging.getLogger(__name__)


def validate_limit(limit: int) -> None:
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
        raise ValueError("limit must be a positive integer")


def validate_offset(offset: int) -> None:
    if not isinstance(offset, int) or isinstance(offset, bool) or offset < 0:
        raise ValueError("offset must be a non-negative integer")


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
        source_generation = index.metadata.get("corpus_generation_id", "base")
        if not isinstance(source_generation, str) or not source_generation:
            raise EmbeddingStorageError("embedding metadata has an invalid corpus_generation_id")
        self.embedding_generation_id = source_generation
        self.covered_doc_ids = frozenset(int(doc_id) for doc_id in self._doc_ids)

    def _fetch(self, doc_ids: list[int]) -> dict[int, dict]:
        """Accept the Phase 5 store (list of documents) or a doc_id mapping."""
        found = self._documents.get_many(doc_ids)
        if isinstance(found, dict):
            return found
        return {document["doc_id"]: document for document in found}

    def search(self, query: str, limit: int = 10, offset: int = 0) -> list[SearchResult]:
        return self.search_with_snapshot(query, limit, None, offset)

    def coverage_for(self, snapshot) -> SemanticCoverage:
        """Report valid vectors intersected with one selected content generation."""
        from ..indexing.delta_index import DeltaGenerationSnapshot

        if not isinstance(snapshot, DeltaGenerationSnapshot):
            raise TypeError("snapshot must be a DeltaGenerationSnapshot")
        current_ids = frozenset(snapshot.document_store.doc_ids())
        generation_chain = set()
        current = snapshot
        while current is not None:
            generation_chain.add(current.generation_id)
            current = current.parent_generation
        generation_is_compatible = self.embedding_generation_id in generation_chain
        covered = (
            self.covered_doc_ids.intersection(current_ids)
            if generation_is_compatible
            else frozenset()
        )
        return SemanticCoverage(
            model_name=self._model.name,
            model_version=self._model.version,
            dimension=self._model.dimension,
            embedding_generation_id=self.embedding_generation_id,
            active_generation_id=snapshot.generation_id,
            covered_doc_ids=frozenset(covered),
            pending_doc_ids=frozenset(current_ids.difference(covered)),
        )

    def search_with_snapshot(
        self, query: str, limit: int = 10, snapshot=None, offset: int = 0
    ) -> list[SearchResult]:
        if not isinstance(query, str):
            raise ValueError("query must be a string")
        validate_limit(limit)
        validate_offset(offset)
        # A query with no keyword tokens is empty here too, as in Phase 5.
        if not self._processor.process(query).tokens or self._doc_ids.size == 0:
            return []
        documents = self._documents
        doc_ids = self._doc_ids
        eligible = None
        if snapshot is not None:
            coverage = self.coverage_for(snapshot)
            documents = snapshot.document_store
            eligible = np.fromiter(
                (int(doc_id) in coverage.covered_doc_ids for doc_id in self._doc_ids),
                dtype=np.bool_,
                count=self._doc_ids.size,
            )
            if not eligible.any():
                return []
        vector = unit_vector(self._model.embed_query(prepare_text(query)), self._model.dimension)
        if vector is None:
            return []
        # Mask after scoring instead of boolean-indexing the full embedding
        # matrix. The latter copied ~40 MiB for this corpus on every request.
        scores = (self._matrix @ vector).clip(-1.0, 1.0)
        if eligible is not None:
            doc_ids = self._doc_ids[eligible]
            scores = scores[eligible]

        results: list[SearchResult] = []
        checked, wanted = 0, min(doc_ids.size, offset + limit)
        while len(results) < offset + limit and checked < doc_ids.size:
            ranked = top_k(doc_ids, scores, wanted)
            batch = ranked[checked:]
            requested_ids = [doc_id for doc_id, _ in batch]
            found = self._fetch(requested_ids) if snapshot is None else documents.get_many(requested_ids)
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
                        source_url=document.get("source_url"),
                        author_display_name=document.get("author_display_name"),
                        author_profile_url=document.get("author_profile_url"),
                    )
                )
                if len(results) == offset + limit:
                    break
            checked, wanted = len(ranked), min(doc_ids.size, max(wanted + 1, wanted * 2))
        return results[offset : offset + limit]
