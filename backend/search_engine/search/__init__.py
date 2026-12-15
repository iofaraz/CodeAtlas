"""Search candidate retrieval utilities for CodeAtlas."""

from .candidate_retriever import (
    CandidateDocument,
    CandidatePosting,
    CandidateRetriever,
)
from .document_store import DocumentStore
from .models import SearchPageResult, SearchResult
from .ranker import RankedDocument, Ranker
from .result_hydrator import (
    HydrationError,
    MalformedDocumentError,
    MissingDocumentError,
    ResultHydrator,
)
from .search_service import SearchService

__all__ = [
    "CandidatePosting",
    "CandidateDocument",
    "CandidateRetriever",
    "DocumentStore",
    "RankedDocument",
    "Ranker",
    "SearchResult",
    "SearchPageResult",
    "HydrationError",
    "MissingDocumentError",
    "MalformedDocumentError",
    "ResultHydrator",
    "SearchService",
]
