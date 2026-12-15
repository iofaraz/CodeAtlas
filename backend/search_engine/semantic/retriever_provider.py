"""Load and cache the semantic model selected by a captured generation snapshot."""
from __future__ import annotations

import hashlib
import threading
from collections import OrderedDict

from ..indexing.generation_publication import (
    GenerationPublisher,
    PublicationError,
    _directory_digest,
)
from ..search.search_service import SearchService
from .embedding_storage import load_embeddings
from .errors import SemanticUnavailableError
from .lsa_model import load_query_model
from .semantic_retriever import SemanticRetriever


class SemanticRetrieverProvider:
    """Resolve semantic readers by immutable artifact reference, never by active files."""

    def __init__(self, search_service: SearchService, *, cache_size: int = 2) -> None:
        if isinstance(cache_size, bool) or not isinstance(cache_size, int) or cache_size < 1:
            raise ValueError("cache_size must be a positive integer")
        publisher = search_service.generation_publisher
        if publisher is None:
            raise SemanticUnavailableError("generation publication is not configured")
        self.search_service = search_service
        self.publisher: GenerationPublisher = publisher
        self.root = publisher.store.data_root
        self.cache_size = cache_size
        self._cache: OrderedDict[tuple[str, str, str], SemanticRetriever] = OrderedDict()
        self._lock = threading.RLock()
        self._ensure_base_reference()

    def _ensure_base_reference(self) -> None:
        existing = self.publisher.active_semantic_reference()
        if existing is not None:
            return
        directory = self.root / "indexes" / "semantic"
        try:
            index = load_embeddings(directory)
            model = load_query_model(directory, index.metadata, self.root / "models")
            metadata_path = directory / "embedding_metadata.json"
            metadata_sha = hashlib.sha256(metadata_path.read_bytes()).hexdigest()
            reference = self.publisher.register_base_semantic_reference(
                model_name=model.name,
                model_version=model.version,
                dimension=model.dimension,
                artifact_directory=directory,
                metadata_sha256=metadata_sha,
            )
            retriever = SemanticRetriever(
                index,
                model,
                self.search_service.query_processor,
                self.search_service.document_store,
            )
            key = (reference.artifact_id, reference.model_name, reference.model_version)
            self._cache[key] = retriever
        except Exception as error:
            raise SemanticUnavailableError("base semantic artifacts are unavailable") from error

    def _load(self, snapshot) -> SemanticRetriever:
        reference = getattr(snapshot, "semantic_reference", None)
        if reference is None or reference.publication_status != "published":
            raise SemanticUnavailableError("snapshot has no published semantic model")
        key = (reference.artifact_id, reference.model_name, reference.model_version)
        with self._lock:
            cached = self._cache.get(key)
            if cached is not None:
                self._cache.move_to_end(key)
                return cached
            directory = (self.root / reference.artifact_path).resolve()
            if self.root not in directory.parents or not directory.is_dir():
                raise SemanticUnavailableError("published semantic artifact directory is missing")
            try:
                if _directory_digest(directory) != reference.artifact_sha256:
                    raise PublicationError("published semantic artifact checksum mismatch")
                nested = directory / "semantic"
                semantic_directory = nested if nested.is_dir() else directory
                metadata_path = semantic_directory / "embedding_metadata.json"
                if hashlib.sha256(metadata_path.read_bytes()).hexdigest() != reference.metadata_sha256:
                    raise PublicationError("published embedding metadata checksum mismatch")
                index = load_embeddings(semantic_directory)
                if index.metadata.get("corpus_generation_id", "base") != reference.source_generation_id:
                    raise PublicationError("embedding source generation differs from SQLite reference")
                model = load_query_model(semantic_directory, index.metadata, self.root / "models")
                if (model.name, model.version, model.dimension) != (
                    reference.model_name, reference.model_version, reference.dimension
                ):
                    raise PublicationError("loaded semantic model differs from SQLite reference")
                retriever = SemanticRetriever(
                    index, model, self.search_service.query_processor,
                    self.search_service.document_store,
                )
            except Exception as error:
                raise SemanticUnavailableError("published semantic artifacts failed validation") from error
            self._cache[key] = retriever
            while len(self._cache) > self.cache_size:
                self._cache.popitem(last=False)
            return retriever

    def search_with_snapshot(
        self, query: str, limit: int = 10, snapshot=None, offset: int = 0
    ):
        if snapshot is None:
            raise SemanticUnavailableError("semantic search requires a captured generation snapshot")
        return self._load(snapshot).search_with_snapshot(query, limit, snapshot, offset)

    def coverage_for(self, snapshot):
        return self._load(snapshot).coverage_for(snapshot)

    def search(self, query: str, limit: int = 10, offset: int = 0):
        with self.search_service.capture_generation_snapshot() as snapshot:
            return self.search_with_snapshot(query, limit, snapshot, offset)
