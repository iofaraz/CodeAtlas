"""Embedding model interface for LSA semantic retrieval.

Retrieval code depends only on ``EmbeddingModel``, so a model can be replaced
without touching storage, similarity or ranking.
"""
from __future__ import annotations

from typing import Protocol, Sequence

import numpy as np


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
