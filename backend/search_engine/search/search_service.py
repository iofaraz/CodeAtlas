"""Keyword search orchestration for CodeAtlas."""

from ..indexing.barrels import BarrelMetadata, BarrelStorage
from ..indexing.lexicon import Lexicon
from ..query import LexiconLookup, QueryProcessor
from .candidate_retriever import CandidateRetriever
from .document_store import DocumentStore
from .models import SearchResult
from .ranker import Ranker
from .result_hydrator import ResultHydrator


class SearchService:
    """Coordinate keyword-query processing through result hydration."""

    def __init__(
        self,
        query_processor: QueryProcessor,
        lexicon_lookup: LexiconLookup,
        candidate_retriever: CandidateRetriever,
        ranker: Ranker,
        result_hydrator: ResultHydrator,
        lexicon: Lexicon,
        barrel_storage: BarrelStorage,
        barrel_metadata: BarrelMetadata,
        document_store: DocumentStore,
        total_documents: int,
    ) -> None:
        """Create a search service from its processing and data dependencies."""
        if isinstance(total_documents, bool) or not isinstance(total_documents, int):
            raise TypeError("total_documents must be a positive integer")
        if total_documents <= 0:
            raise ValueError("total_documents must be a positive integer")

        self.query_processor = query_processor
        self.lexicon_lookup = lexicon_lookup
        self.candidate_retriever = candidate_retriever
        self.ranker = ranker
        self.result_hydrator = result_hydrator
        self.lexicon = lexicon
        self.barrel_storage = barrel_storage
        self.barrel_metadata = barrel_metadata
        self.document_store = document_store
        self.total_documents = total_documents

    def search(self, query: str, limit: int = 10) -> list[SearchResult]:
        """Run a keyword query and return ranked, hydrated search results."""
        if not isinstance(query, str):
            raise TypeError("query must be a string")
        if isinstance(limit, bool) or not isinstance(limit, int):
            raise TypeError("limit must be a positive integer")
        if limit <= 0:
            raise ValueError("limit must be a positive integer")

        processed_query = self.query_processor.process(query)
        if not processed_query.unique_tokens:
            return []

        query_terms = self.lexicon_lookup.resolve(processed_query, self.lexicon)
        if not query_terms:
            return []

        candidates = self.candidate_retriever.retrieve(
            query_terms,
            self.barrel_storage,
            self.barrel_metadata,
        )
        if not candidates:
            return []

        ranked_documents = self.ranker.rank(
            candidates,
            query_terms,
            self.total_documents,
            limit,
        )
        if not ranked_documents:
            return []

        return self.result_hydrator.hydrate(
            ranked_documents,
            self.document_store,
        )
