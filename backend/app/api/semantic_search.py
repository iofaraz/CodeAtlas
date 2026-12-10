"""Semantic and hybrid search route. Separate from the keyword route in search.py,
which it only imports from (it does not modify it)."""

import logging
import os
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


class SemanticSearchResponse(BaseModel):
    query: str
    mode: str
    total: int
    results: list[SemanticResultResponse]


def build_semantic_retriever(search_service: SearchService):
    """Load the semantic index; imported lazily so keyword search never needs it."""
    from backend.search_engine.semantic.embedding_storage import load_embeddings
    from backend.search_engine.semantic.lsa_model import load_query_model
    from backend.search_engine.semantic.semantic_retriever import SemanticRetriever

    configured = os.environ.get("CODEATLAS_ROOT")
    root = (Path(configured).expanduser() if configured else PROJECT_ROOT).resolve()
    directory = root / "indexes" / "semantic"
    index = load_embeddings(directory)
    model = load_query_model(directory, index.metadata, root / "models")
    return SemanticRetriever(
        index, model, search_service.query_processor, search_service.document_store
    )


def get_semantic_retriever(request: Request, search_service: SearchService):
    with _LOCK:
        retriever = getattr(request.app.state, "semantic_retriever", None)
        if retriever is None:
            try:
                retriever = build_semantic_retriever(search_service)
            except (ImportError, RuntimeError) as error:
                logger.exception("semantic search could not be loaded")
                raise HTTPException(
                    status_code=503, detail="semantic search is not available"
                ) from error
            request.app.state.semantic_retriever = retriever
    return retriever


@router.get("/api/semantic-search", response_model=SemanticSearchResponse)
def semantic_search(
    request: Request,
    q: str = Query(..., min_length=1),
    limit: int = Query(10, gt=0),
    mode: Literal["semantic", "hybrid"] = Query("semantic"),
    search_service: SearchService = Depends(get_search_service),
) -> SemanticSearchResponse:
    if not q.strip():
        raise HTTPException(status_code=422, detail="q must contain a non-space character")
    from backend.search_engine.semantic.hybrid_search import HybridSearchService

    retriever = get_semantic_retriever(request, search_service)
    results = HybridSearchService(search_service, retriever).search(q, limit, mode)
    items = [
        SemanticResultResponse(
            doc_id=r.doc_id, score=r.score, title=r.title, body=r.body,
            tags=r.tags, source=getattr(r, "source", mode),
        )
        for r in results
    ]
    return SemanticSearchResponse(query=q, mode=mode, total=len(items), results=items)
