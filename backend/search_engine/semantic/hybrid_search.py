"""Hybrid ranking (Reciprocal Rank Fusion) on top of the Phase 5 search service."""
from __future__ import annotations

from contextlib import nullcontext
from dataclasses import dataclass
from typing import Any, Protocol, Sequence

from ..search.models import SearchResult
from .models import SemanticSearchResult
from .semantic_retriever import validate_limit
from .errors import SemanticUnavailableError

MODES = ("keyword", "semantic", "hybrid")


class Retriever(Protocol):
    def search(self, query: str, limit: int = 10) -> list[SearchResult]: ...


@dataclass(frozen=True)
class HybridSearchOutcome:
    results: list[SearchResult]
    semantic_coverage: dict[str, Any] | None = None
    total: int | None = None


def reciprocal_rank_fusion(
    rankings: Sequence[Sequence[SearchResult]], k: int = 60, limit: int = 10,
    *, semantic_result_ids: set[int] | frozenset[int] | None = None,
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
            source_url=first_seen[d].source_url,
            author_display_name=first_seen[d].author_display_name,
            author_profile_url=first_seen[d].author_profile_url,
            source=(
                "hybrid" if semantic_result_ids is None or d in semantic_result_ids
                else "keyword_only"
            ),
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

    def search(
        self, query: str, limit: int = 10, mode: str = "keyword", offset: int = 0
    ) -> list[SearchResult]:
        return self.search_with_metadata(query, limit, mode, offset).results

    def search_with_metadata(
        self, query: str, limit: int = 10, mode: str = "keyword", offset: int = 0
    ) -> HybridSearchOutcome:
        if mode not in MODES:
            raise ValueError(f"mode must be one of {MODES}")
        validate_limit(limit)
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise ValueError("offset must be a non-negative integer")
        if mode == "keyword":
            page_method = getattr(self._keyword, "search_page", None)
            if callable(page_method):
                page = page_method(query, limit, offset)
                return HybridSearchOutcome(page.results, total=page.total)
            results = self._keyword.search(query, limit=offset + limit)
            return HybridSearchOutcome(results[offset : offset + limit], total=len(results))
        if self._semantic is None:
            raise SemanticUnavailableError("semantic search is not available")
        capture = getattr(self._keyword, "capture_generation_snapshot", None)
        context = capture() if callable(capture) else nullcontext(None)
        with context as snapshot:
            depth = offset + limit if mode == "semantic" else max(limit, self._depth)
            semantic_results = self._semantic_with_snapshot(
                query, limit if mode == "semantic" else depth, snapshot,
                offset=offset if mode == "semantic" else 0,
            )
            coverage_for = getattr(self._semantic, "coverage_for", None)
            coverage = coverage_for(snapshot) if snapshot is not None and callable(coverage_for) else None
            coverage_metadata = coverage.as_dict() if coverage is not None else None
            covered_ids = getattr(coverage, "covered_doc_ids", None)
            if covered_ids is not None:
                semantic_results = [
                    result for result in semantic_results if result.doc_id in covered_ids
                ]
            if mode == "semantic":
                if not self._query_has_tokens(query, self._keyword):
                    total = 0
                elif covered_ids is not None:
                    total = len(covered_ids)
                else:
                    total = len(semantic_results) + offset
                return HybridSearchOutcome(semantic_results, coverage_metadata, total)
            keyword_results = self._keyword_with_snapshot(query, depth, snapshot)
            semantic_ids = {result.doc_id for result in semantic_results}
            fused = reciprocal_rank_fusion(
                [keyword_results, semantic_results],
                k=self._rrf_k,
                limit=depth,
                semantic_result_ids=semantic_ids if coverage is not None else None,
            )
            return HybridSearchOutcome(
                fused[offset : offset + limit], coverage_metadata, len(fused)
            )

    @staticmethod
    def _query_has_tokens(query: str, keyword_service) -> bool:
        processor = getattr(keyword_service, "query_processor", None)
        process = getattr(processor, "process", None)
        return bool(process(query).tokens) if callable(process) else True

    def _semantic_with_snapshot(self, query: str, limit: int, snapshot, *, offset: int = 0):
        method = getattr(self._semantic, "search_with_snapshot", None)
        if callable(method):
            if offset:
                return method(query, limit=limit, snapshot=snapshot, offset=offset)
            return method(query, limit=limit, snapshot=snapshot)
        results = self._semantic.search(query, limit=offset + limit)
        return results[offset : offset + limit]

    def _keyword_with_snapshot(self, query: str, limit: int, snapshot):
        method = getattr(self._keyword, "search_with_snapshot", None)
        return method(query, limit, snapshot) if callable(method) else self._keyword.search(query, limit=limit)
