"""Keyword search orchestration for CodeAtlas."""

from contextlib import contextmanager
from threading import RLock

from ..indexing.barrels import BarrelMetadata, BarrelStorage
from ..indexing.delta_lexicon import LexiconReader
from ..query import LexiconLookup, QueryProcessor
from .candidate_retriever import CandidateRetriever
from .document_store import DocumentStore
from .models import SearchPageResult, SearchResult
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
        self._base_resource_lock = RLock()
        output_directory = getattr(self.barrel_storage, "output_directory", None)
        initial_root = (
            output_directory.resolve().parents[1]
            if output_directory is not None
            else self.document_store._path.resolve().parents[2]
        )
        self._base_resources = {
            initial_root: (self.barrel_storage, self.barrel_metadata)
        }

    def search(self, query: str, limit: int = 10) -> list[SearchResult]:
        """Run a keyword query and return ranked, hydrated search results."""
        return self.search_page(query, limit).results

    def search_page(self, query: str, limit: int = 10, offset: int = 0) -> SearchPageResult:
        """Return one page of keyword results and the exact matching count."""
        if not isinstance(query, str):
            raise TypeError("query must be a string")
        if isinstance(limit, bool) or not isinstance(limit, int):
            raise TypeError("limit must be a positive integer")
        if limit <= 0:
            raise ValueError("limit must be a positive integer")
        self._validate_offset(offset)

        with self.capture_generation_snapshot() as snapshot:
            return self.search_page_with_snapshot(query, limit, offset, snapshot)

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
        return self.search_page_with_snapshot(query, limit, 0, snapshot).results

    def search_page_with_snapshot(
        self, query: str, limit: int, offset: int, snapshot
    ) -> SearchPageResult:
        """Retrieve a keyword page from a caller-captured generation."""
        if not isinstance(query, str):
            raise TypeError("query must be a string")
        if isinstance(limit, bool) or not isinstance(limit, int):
            raise TypeError("limit must be a positive integer")
        if limit <= 0:
            raise ValueError("limit must be a positive integer")
        self._validate_offset(offset)
        return self._search_page_in_snapshot(query, limit, offset, snapshot)

    @staticmethod
    def _validate_offset(offset: int) -> None:
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise ValueError("offset must be a non-negative integer")

    def _search_page_in_snapshot(self, query, limit, offset, snapshot):
        processed_query = self.query_processor.process(query)
        if not processed_query.unique_tokens:
            return SearchPageResult([], 0)

        lexicon = snapshot.combined_lexicon if snapshot is not None else self.lexicon
        query_terms = self.lexicon_lookup.resolve(processed_query, lexicon)
        if not query_terms or len(query_terms) < len(processed_query.unique_tokens):
            return SearchPageResult([], 0)

        if snapshot is None:
            candidates = self.candidate_retriever.retrieve(
                query_terms, self.barrel_storage, self.barrel_metadata
            )
        else:
            storage, metadata = self._resources_for_base(snapshot.base_root)
            candidates = self.candidate_retriever.retrieve(
                query_terms, storage, metadata,
                snapshot=snapshot,
            )
        if not candidates:
            return SearchPageResult([], 0)

        document_count = (
            snapshot.document_store.document_count
            if snapshot is not None
            else self.total_documents
        )
        document_store = snapshot.document_store if snapshot is not None else self.document_store
        metadata_lookup = getattr(document_store, "get_metadata_many", None)
        rank_arguments = (candidates, query_terms, document_count, offset + limit)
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
            return SearchPageResult([], 0)

        page = ranked_documents[offset : offset + limit]
        return SearchPageResult(
            self.result_hydrator.hydrate(page, document_store),
            total=len(candidates),
        )

    def _resources_for_base(self, base_root):
        root = base_root.resolve()
        with self._base_resource_lock:
            cached = self._base_resources.get(root)
            if cached is not None:
                return cached
            from ..indexing.barrels import DEFAULT_METADATA_FILENAME

            directory = root / "indexes" / "barrels"
            metadata = BarrelMetadata.load(directory / DEFAULT_METADATA_FILENAME)
            resources = (BarrelStorage(directory), metadata)
            self._base_resources[root] = resources
            return resources
