"""Embedding model interface and the default offline implementation.

Retrieval code depends only on ``EmbeddingModel``, so a model can be replaced
without touching storage, similarity or ranking.
"""
from __future__ import annotations

from pathlib import Path
from typing import Protocol, Sequence

import numpy as np

DEFAULT_MODEL_NAME = "BAAI/bge-small-en-v1.5"
DEFAULT_MODEL_VERSION = "v1.5-qdrant-onnx-q"
DEFAULT_DIMENSION = 384
# Instruction the model authors recommend for short queries (not for documents).
BGE_QUERY_PREFIX = "Represent this sentence for searching relevant passages: "


class ModelUnavailableError(RuntimeError):
    """The embedding runtime or the model files are not available."""


class EmbeddingModel(Protocol):
    name: str
    version: str
    dimension: int

    def embed_documents(self, texts: Sequence[str]) -> np.ndarray:
        """Return an array of shape (len(texts), dimension)."""

    def embed_query(self, text: str) -> np.ndarray:
        """Return an array of shape (dimension,)."""


class FastEmbedModel:
    """bge-small-en-v1.5 on ONNX Runtime through ``fastembed`` (CPU, no PyTorch).

    With ``allow_download=False`` (the default) only cached files are used, so
    queries never need the network.
    """

    name = DEFAULT_MODEL_NAME
    version = DEFAULT_MODEL_VERSION
    dimension = DEFAULT_DIMENSION

    def __init__(self, cache_dir: str | Path | None = None, allow_download: bool = False) -> None:
        try:
            from fastembed import TextEmbedding
        except ImportError as error:
            raise ModelUnavailableError(
                "fastembed is not installed; run: pip install -r docs/requirements/requirements-semantic.txt"
            ) from error
        try:
            self._model = TextEmbedding(
                model_name=self.name,
                cache_dir=None if cache_dir is None else str(cache_dir),
                local_files_only=not allow_download,
            )
        except Exception as error:  # fastembed raises several unrelated types
            raise ModelUnavailableError(
                f"could not load {self.name}. Download it once with "
                "scripts/build_document_embeddings.py --download"
            ) from error

    def embed_documents(self, texts: Sequence[str]) -> np.ndarray:
        if not texts:
            return np.empty((0, self.dimension), dtype=np.float32)
        vectors = self._model.embed(list(texts), batch_size=len(texts))
        return np.asarray(list(vectors), dtype=np.float32)

    def embed_query(self, text: str) -> np.ndarray:
        return self.embed_documents([BGE_QUERY_PREFIX + text])[0]
