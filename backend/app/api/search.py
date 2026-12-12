"""Keyword search API route and its application-scoped dependency."""

import os
from pathlib import Path
from threading import Lock
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel

from backend.search_engine.indexing.barrels import (
    DEFAULT_METADATA_FILENAME,
    BarrelMetadata,
    BarrelStorage,
)
from backend.search_engine.indexing.lexicon import Lexicon
from backend.search_engine.dynamic_state import DynamicStateStore
from backend.search_engine.indexing.generation_publication import GenerationPublisher
from backend.search_engine.query import LexiconLookup, QueryProcessor
from backend.search_engine.search import (
    CandidateRetriever,
    DocumentStore,
    Ranker,
    ResultHydrator,
    SearchService,
)


PROJECT_ROOT = Path(__file__).resolve().parents[3]
_SEARCH_SERVICE_LOCK = Lock()
router = APIRouter()


class SearchResultResponse(BaseModel):
    """Public JSON shape for an individual search result."""

    doc_id: int
    score: float
    title: str
    body: str
    tags: list[str]
    source: str | None = None


class SearchResponse(BaseModel):
    """Public JSON envelope for keyword-search responses."""

    query: str
    total: int
    results: list[SearchResultResponse]
    semantic_coverage: dict | None = None


def build_search_service() -> SearchService:
    """Load configured index data and construct the search dependencies."""
    configured_root = os.environ.get("CODEATLAS_ROOT")
    root = Path(configured_root).expanduser() if configured_root else PROJECT_ROOT
    root = root.resolve()

    documents_path = root / "data" / "processed" / "documents.jsonl"
    barrels_directory = root / "indexes" / "barrels"
    lexicon = Lexicon.load(root)
    barrel_metadata = BarrelMetadata.load(
        barrels_directory / DEFAULT_METADATA_FILENAME
    )
    barrel_storage = BarrelStorage(barrels_directory)
    document_store = DocumentStore(documents_path)
    # The publisher reads its active pointer at request time; the cached service
    # therefore never holds a process-wide generation snapshot.
    dynamic_state = DynamicStateStore(root)

    return SearchService(
        query_processor=QueryProcessor(),
        lexicon_lookup=LexiconLookup(),
        candidate_retriever=CandidateRetriever(),
        ranker=Ranker(),
        result_hydrator=ResultHydrator(),
        lexicon=lexicon,
        barrel_storage=barrel_storage,
        barrel_metadata=barrel_metadata,
        document_store=document_store,
        total_documents=document_store.document_count,
        generation_publisher=GenerationPublisher(dynamic_state),
    )


def get_search_service(request: Request) -> SearchService:
    """Return the app's cached SearchService, initializing it on first use."""
    service = getattr(request.app.state, "search_service", None)
    if service is not None:
        return service

    with _SEARCH_SERVICE_LOCK:
        service = getattr(request.app.state, "search_service", None)
        if service is None:
            service = build_search_service()
            request.app.state.search_service = service
    return service


@router.get("/api/search", response_model=SearchResponse, response_model_exclude_none=True)
def search(
    request: Request,
    q: str = Query(..., min_length=1),
    limit: int = Query(10, gt=0),
    mode: Literal["keyword", "semantic", "hybrid"] = Query("keyword"),
    search_service: SearchService = Depends(get_search_service),
) -> SearchResponse:
    """Search indexed documents by keyword, semantic similarity, or both."""
    if not q.strip():
        raise HTTPException(
            status_code=422,
            detail="q must contain at least one non-whitespace character",
        )

    if mode == "keyword":
        results = search_service.search(q, limit)
        semantic_coverage = None
    else:
        from backend.app.api.semantic_search import get_semantic_retriever
        from backend.search_engine.semantic.hybrid_search import HybridSearchService

        retriever = get_semantic_retriever(request, search_service)
        try:
            outcome = HybridSearchService(search_service, retriever).search_with_metadata(q, limit, mode)
            results = outcome.results
            semantic_coverage = outcome.semantic_coverage
            if semantic_coverage is not None and semantic_coverage.get("status") == "ready":
                semantic_coverage = None
        except ValueError as error:
            raise HTTPException(status_code=400, detail="invalid search request") from error
        except Exception as error:
            from backend.search_engine.semantic.errors import SemanticUnavailableError

            if isinstance(error, SemanticUnavailableError):
                raise HTTPException(status_code=503, detail="semantic search is not available") from error
            raise
    response_results = [
        SearchResultResponse(
            doc_id=result.doc_id,
            score=result.score,
            title=result.title,
            body=result.body,
            tags=result.tags,
            source=getattr(result, "source", None),
        )
        for result in results
    ]
    return SearchResponse(
        query=q,
        total=len(response_results),
        results=response_results,
        semantic_coverage=semantic_coverage,
    )
