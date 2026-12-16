"""Semantic and hybrid search route. Separate from the keyword route in search.py,
which it only imports from (it does not modify it)."""

import logging
from pathlib import Path
from threading import Lock
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel

from backend.app.api.search import get_search_service
from backend.search_engine.search import SearchService

PROJECT_ROOT = Path(__file__).resolve().parents[3]
_LOCK = Lock()
logger = logging.getLogger(__name__)
router = APIRouter()


class SemanticResultResponse(BaseModel):
    doc_id: int
    score: float
    title: str
    body: str
    tags: list[str]
    source: str
    source_url: str | None = None
    author_display_name: str | None = None
    author_profile_url: str | None = None


class SemanticSearchResponse(BaseModel):
    query: str
    mode: str
    total: int
    results: list[SemanticResultResponse]
    semantic_coverage: dict | None = None


def build_semantic_retriever(search_service: SearchService):
    """Build a lazy provider for exact models captured with generation snapshots."""
    from backend.search_engine.semantic.retriever_provider import SemanticRetrieverProvider

    return SemanticRetrieverProvider(search_service)


def get_semantic_retriever(request: Request, search_service: SearchService):
    with _LOCK:
        retriever = getattr(request.app.state, "semantic_retriever", None)
        if retriever is None:
            try:
                retriever = build_semantic_retriever(search_service)
            except Exception as error:
                logger.exception("semantic search could not be loaded")
                raise HTTPException(
                    status_code=503, detail="semantic search is not available"
                ) from error
            request.app.state.semantic_retriever = retriever
    return retriever


@router.get("/api/semantic-search", response_model=SemanticSearchResponse, response_model_exclude_none=True)
def semantic_search(
    request: Request,
    q: str = Query(..., min_length=1),
    limit: int = Query(10, gt=0),
    offset: int = Query(0, ge=0),
    mode: Literal["semantic", "hybrid"] = Query("semantic"),
    search_service: SearchService = Depends(get_search_service),
) -> SemanticSearchResponse:
    if not q.strip():
        raise HTTPException(status_code=422, detail="q must contain a non-space character")
    from backend.search_engine.semantic.hybrid_search import HybridSearchService

    retriever = get_semantic_retriever(request, search_service)
    try:
        outcome = HybridSearchService(search_service, retriever).search_with_metadata(
            q, limit, mode, offset
        )
    except Exception as error:
        from backend.search_engine.semantic.errors import SemanticUnavailableError

        if isinstance(error, SemanticUnavailableError):
            raise HTTPException(status_code=503, detail="semantic search is not available") from error
        raise
    results = outcome.results
    items = [
        SemanticResultResponse(
            doc_id=r.doc_id, score=r.score, title=r.title, body=r.body,
            tags=r.tags, source=getattr(r, "source", mode),
            source_url=getattr(r, "source_url", None),
            author_display_name=getattr(r, "author_display_name", None),
            author_profile_url=getattr(r, "author_profile_url", None),
        )
        for r in results
    ]
    coverage = outcome.semantic_coverage
    if coverage is not None and coverage.get("status") == "ready":
        coverage = None
    return SemanticSearchResponse(
        query=q, mode=mode,
        total=outcome.total if outcome.total is not None else len(items),
        results=items,
        semantic_coverage=coverage,
    )
