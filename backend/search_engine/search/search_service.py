"""Keyword search orchestration for CodeAtlas."""

from contextlib import contextmanager

from ..indexing.barrels import BarrelMetadata, BarrelStorage
from ..indexing.delta_lexicon import LexiconReader
from ..query import LexiconLookup, QueryProcessor
from .candidate_retriever import CandidateRetriever
from .document_store import DocumentStore
from .models import SearchResult
from .ranker import Ranker
from .result_hydrator import ResultHydrator
from ..indexing.generation_publication import GenerationPublisher


class SearchService:
    """Coordinate keyword-query processing through result hydration."""

    def __init__(
        self,
        query_processor: QueryProcessor,
        lexicon_lookup: LexiconLookup,
        candidate_retriever: CandidateRetriever,
        ranker: Ranker,
        result_hydrator: ResultHydrator,
        lexicon: LexiconReader,
        barrel_storage: BarrelStorage,
        barrel_metadata: BarrelMetadata,
        document_store: DocumentStore,
        total_documents: int,
        generation_publisher: GenerationPublisher | None = None,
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
        self.generation_publisher = generation_publisher

    def search(self, query: str, limit: int = 10) -> list[SearchResult]:
        """Run a keyword query and return ranked, hydrated search results."""
        if not isinstance(query, str):
            raise TypeError("query must be a string")
        if isinstance(limit, bool) or not isinstance(limit, int):
            raise TypeError("limit must be a positive integer")
        if limit <= 0:
            raise ValueError("limit must be a positive integer")

        with self.capture_generation_snapshot() as snapshot:
            return self.search_with_snapshot(query, limit, snapshot)

    @contextmanager
    def capture_generation_snapshot(self):
        """Hold one generation lease for a composed semantic/hybrid request."""
        if self.generation_publisher is None:
            yield None
        else:
            with self.generation_publisher.capture_snapshot() as snapshot:
                yield snapshot

    def search_with_snapshot(self, query: str, limit: int, snapshot) -> list[SearchResult]:
        """Run keyword retrieval using a caller-captured generation, without recapturing."""
        if not isinstance(query, str):
            raise TypeError("query must be a string")
        if isinstance(limit, bool) or not isinstance(limit, int):
            raise TypeError("limit must be a positive integer")
        if limit <= 0:
            raise ValueError("limit must be a positive integer")
        return self._search_in_snapshot(query, limit, snapshot)

    def _search_in_snapshot(self, query, limit, snapshot):
        processed_query = self.query_processor.process(query)
        if not processed_query.unique_tokens:
            return []

        lexicon = snapshot.combined_lexicon if snapshot is not None else self.lexicon
        query_terms = self.lexicon_lookup.resolve(processed_query, lexicon)
        if not query_terms:
            return []

        if snapshot is None:
            candidates = self.candidate_retriever.retrieve(
                query_terms, self.barrel_storage, self.barrel_metadata
            )
        else:
            candidates = self.candidate_retriever.retrieve(
                query_terms, self.barrel_storage, self.barrel_metadata,
                snapshot=snapshot,
            )
        if not candidates:
            return []

        document_count = (
            snapshot.document_store.document_count
            if snapshot is not None
            else self.total_documents
        )
        document_store = snapshot.document_store if snapshot is not None else self.document_store
        metadata_lookup = getattr(document_store, "get_metadata_many", None)
        rank_arguments = (candidates, query_terms, document_count, limit)
        if callable(metadata_lookup):
            ranked_documents = self.ranker.rank(
                *rank_arguments,
                metadata_by_doc_id=metadata_lookup(
                    [candidate.doc_id for candidate in candidates]
                ),
            )
        else:
            ranked_documents = self.ranker.rank(*rank_arguments)
        if not ranked_documents:
            return []

        return self.result_hydrator.hydrate(ranked_documents, document_store)
