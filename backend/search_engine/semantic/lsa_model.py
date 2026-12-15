"""Latent Semantic Analysis: TF-IDF followed by truncated SVD.

No pretrained model and no download: word relationships are learned from the
project's own documents. Uses the Phase 5 tokenizer through QueryProcessor.
"""
from __future__ import annotations

import hashlib
import math
import os
from collections import Counter
from pathlib import Path
from typing import Sequence

import numpy as np
from scipy.sparse import csr_matrix
from scipy.sparse.linalg import svds

from ..query.query_processor import QueryProcessor
from .document_embeddings import prepare_document_text
from .document_store import iter_documents
from .embedding_model import EmbeddingModel, ModelUnavailableError

LSA_NAME = "codeatlas/lsa-tfidf-svd"
LSA_FILE = "lsa_model.npz"


class LsaModel:
    """Implements the ``EmbeddingModel`` interface."""

    name = LSA_NAME

    def __init__(self, terms: list[str], idf: np.ndarray, projection: np.ndarray) -> None:
        """``projection`` has one row per term and one column per dimension."""
        self._terms = terms
        self._ids = {term: i for i, term in enumerate(terms)}
        self._idf = np.asarray(idf, dtype=np.float32)
        self._projection = np.asarray(projection, dtype=np.float32)
        self._processor = QueryProcessor()
        self.dimension = int(self._projection.shape[1])
        digest = hashlib.sha256("\n".join(terms).encode())
        digest.update(self._projection.tobytes())
        # Changes on every refit, so an index built with another fit is rejected.
        self.version = digest.hexdigest()[:16]

    def _weights(self, text: str) -> tuple[list[int], np.ndarray]:
        """Unit-length TF-IDF weights: (1 + ln tf) * idf for known terms."""
        counts = Counter(
            self._ids[t] for t in self._processor.process(text).tokens if t in self._ids
        )
        columns = sorted(counts)
        weights = np.array(
            [(1 + math.log(counts[c])) * self._idf[c] for c in columns], dtype=np.float32
        )
        if columns:
            weights /= np.linalg.norm(weights)
        return columns, weights

    def embed_documents(self, texts: Sequence[str]) -> np.ndarray:
        vectors = np.zeros((len(texts), self.dimension), dtype=np.float32)
        for row, text in enumerate(texts):
            columns, weights = self._weights(text)
            if columns:
                vectors[row] = weights @ self._projection[columns]
        return vectors

    def embed_query(self, text: str) -> np.ndarray:
        return self.embed_documents([text])[0]

    @classmethod
    def fit(
        cls,
        documents_path: str | Path,
        dimension: int = 200,
        min_df: int = 2,
        max_terms: int = 50_000,
    ) -> "LsaModel":
        """Learn vocabulary, IDF and projection in two passes over the documents."""
        if dimension < 1 or min_df < 1 or max_terms < 2:
            raise ValueError("dimension and min_df must be >= 1 and max_terms >= 2")
        processor = QueryProcessor()

        def tokenized():
            for _, document in iter_documents(documents_path):
                yield processor.process(prepare_document_text(document)).tokens

        df: Counter[str] = Counter()
        total = 0
        for tokens in tokenized():
            df.update(set(tokens))
            total += 1
        common = sorted((t for t in df if df[t] >= min_df), key=lambda t: (-df[t], t))
        terms = sorted(common[:max_terms])
        if total < 2 or len(terms) < 2:
            raise ValueError("LSA needs at least 2 documents and 2 repeated terms")
        idf = np.array(
            [math.log((total + 1) / (df[t] + 1)) + 1 for t in terms], dtype=np.float32
        )

        # A temporary model supplies the same weighting as queries.
        weigher = cls(terms, idf, np.zeros((len(terms), 1), dtype=np.float32))
        data: list[np.ndarray] = []
        indices: list[int] = []
        pointers = [0]
        for _, document in iter_documents(documents_path):
            columns, weights = weigher._weights(prepare_document_text(document))
            indices += columns
            data.append(weights)
            pointers.append(len(indices))
        matrix = csr_matrix(
            (np.concatenate(data), indices, pointers), shape=(total, len(terms))
        )

        k = min(dimension, min(matrix.shape) - 1)
        start = np.random.default_rng(0).standard_normal(min(matrix.shape))
        _, _, vt = svds(matrix, k=k, v0=start)
        return cls(terms, idf, vt[::-1].T)  # strongest component first

    def save(self, directory: str | Path) -> None:
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        temporary = directory / (LSA_FILE + ".tmp")
        with temporary.open("wb") as handle:
            np.savez(
                handle,
                terms=np.array("\n".join(self._terms)),
                idf=self._idf,
                projection=self._projection,
            )
        os.replace(temporary, directory / LSA_FILE)

    @classmethod
    def load(cls, directory: str | Path) -> "LsaModel":
        try:
            with np.load(Path(directory) / LSA_FILE, allow_pickle=False) as data:
                return cls(str(data["terms"]).split("\n"), data["idf"], data["projection"])
        except (OSError, KeyError, ValueError) as error:
            raise ModelUnavailableError(f"could not load {LSA_FILE}; rebuild") from error


def load_query_model(
    index_directory: str | Path, metadata: dict, cache_dir: str | Path | None = None
) -> EmbeddingModel:
    """Return the LSA model that built the index described by ``metadata``."""
    del cache_dir
    if metadata.get("model_name") == LSA_NAME:
        return LsaModel.load(index_directory)
    raise ModelUnavailableError(
        f"unsupported semantic model {metadata.get('model_name')!r}; only {LSA_NAME!r} is supported"
    )
