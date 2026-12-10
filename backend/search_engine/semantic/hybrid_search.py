"""Hybrid ranking (Reciprocal Rank Fusion) on top of the Phase 5 search service."""
from __future__ import annotations

from typing import Protocol, Sequence

from ..search.models import SearchResult
from .models import SemanticSearchResult
from .semantic_retriever import validate_limit

MODES = ("keyword", "semantic", "hybrid")


class SemanticUnavailableError(RuntimeError):
    """Semantic or hybrid mode was requested without a semantic index."""


class Retriever(Protocol):
    def search(self, query: str, limit: int = 10) -> list[SearchResult]: ...


def reciprocal_rank_fusion(
    rankings: Sequence[Sequence[SearchResult]], k: int = 60, limit: int = 10
) -> list[SearchResult]:
    """score(d) = sum over rankings containing d of 1 / (k + rank), rank from 1.

    Only ranks are used, so the rankings' score scales do not matter.
    Ties are broken by ascending doc_id.
    """
    if k < 0:
        raise ValueError("k must not be negative")
    validate_limit(limit)
    scores: dict[int, float] = {}
    first_seen: dict[int, SearchResult] = {}
    for ranking in rankings:
        seen: set[int] = set()
        for result in ranking:
            if result.doc_id in seen:
                continue  # a repeat neither scores twice nor takes up a rank
            seen.add(result.doc_id)
            scores[result.doc_id] = scores.get(result.doc_id, 0.0) + 1.0 / (k + len(seen))
            first_seen.setdefault(result.doc_id, result)
    ordered = sorted(scores, key=lambda doc_id: (-scores[doc_id], doc_id))[:limit]
    return [
        SemanticSearchResult(
            doc_id=d,
            score=scores[d],
            title=first_seen[d].title,
            body=first_seen[d].body,
            tags=first_seen[d].tags,
            source="hybrid",
        )
        for d in ordered
    ]


class HybridSearchService:
    """Same ``search(query, limit, mode)`` contract as ``SearchService``.

    Wraps the Phase 5 service without changing it.
    """

    def __init__(
        self,
        keyword_service: Retriever,
        semantic_retriever: Retriever | None = None,
        rrf_k: int = 60,
        candidate_depth: int = 100,
    ) -> None:
        if rrf_k < 0:
            raise ValueError("rrf_k must not be negative")
        if candidate_depth < 1:
            raise ValueError("candidate_depth must be at least 1")
        self._keyword = keyword_service
        self._semantic = semantic_retriever
        self._rrf_k = rrf_k
        self._depth = candidate_depth

    def search(self, query: str, limit: int = 10, mode: str = "keyword") -> list[SearchResult]:
        if mode not in MODES:
            raise ValueError(f"mode must be one of {MODES}")
        validate_limit(limit)
        if mode == "keyword":
            return self._keyword.search(query, limit=limit)
        if self._semantic is None:
            raise SemanticUnavailableError("semantic search is not available")
        if mode == "semantic":
            return self._semantic.search(query, limit=limit)
        depth = max(limit, self._depth)
        return reciprocal_rank_fusion(
            [
                self._keyword.search(query, limit=depth),
                self._semantic.search(query, limit=depth),
            ],
            k=self._rrf_k,
            limit=limit,
        )
