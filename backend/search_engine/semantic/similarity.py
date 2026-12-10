"""Cosine similarity and deterministic top-k selection."""
from __future__ import annotations

import numpy as np


def unit_vector(vector: np.ndarray, dimension: int | None = None) -> np.ndarray | None:
    """Return ``vector`` scaled to length 1, or None for a zero vector.

    Raises ValueError for a wrong shape or non-finite values.
    """
    array = np.asarray(vector, dtype=np.float64)
    if array.ndim != 1 or array.size == 0:
        raise ValueError("vector must be a non-empty one-dimensional sequence")
    if dimension is not None and array.size != dimension:
        raise ValueError(f"expected {dimension} dimensions, got {array.size}")
    if not np.isfinite(array).all():
        raise ValueError("vector contains NaN or infinite values")
    scale = np.abs(array).max()
    if scale == 0:
        return None
    array = array / scale  # avoids overflow/underflow inside the norm
    return (array / np.linalg.norm(array)).astype(np.float32)


def cosine_similarity(first: np.ndarray, second: np.ndarray) -> float:
    """Cosine similarity in [-1, 1]. A zero vector has similarity 0."""
    a = unit_vector(first)
    b = unit_vector(second, dimension=len(first))
    if a is None or b is None:
        return 0.0
    return float(np.clip(np.dot(a, b), -1.0, 1.0))


def top_k(doc_ids: np.ndarray, scores: np.ndarray, k: int) -> list[tuple[int, float]]:
    """The k best (doc_id, score) pairs: score descending, then doc_id ascending."""
    if k <= 0 or scores.size == 0:
        return []
    if k < scores.size:
        # Keep every row tied with the k-th score so tie-breaking stays exact.
        threshold = np.partition(scores, scores.size - k)[scores.size - k]
        keep = np.flatnonzero(scores >= threshold)
        doc_ids, scores = doc_ids[keep], scores[keep]
    order = np.lexsort((doc_ids, -scores))[:k]
    return [(int(doc_ids[i]), float(scores[i])) for i in order]
