"""Generate document embeddings from the processed documents."""
from __future__ import annotations

from pathlib import Path
from typing import Callable, Iterator

import numpy as np

from .document_store import iter_documents
from .embedding_model import EmbeddingModel
from .embedding_storage import save_embeddings

# Stored with the index; change it whenever the text sent to the model changes.
TEXT_PREPARATION = "title-tags-body/collapsed-whitespace/v1"


def prepare_text(text: str) -> str:
    """The same preparation for queries and documents.

    The model gets whole sentences and applies its own tokenizer; Phase 5's
    keyword tokens would lose words and symbols that carry meaning.
    """
    return " ".join(text.split())


def prepare_document_text(document: dict) -> str:
    """Title, tags, then body: the model truncates long input."""
    parts = [
        document.get("title", ""),
        " ".join(str(tag) for tag in document.get("tags", [])),
        document.get("body", ""),
    ]
    return prepare_text(" ".join(parts))


def _embed_batch(model: EmbeddingModel, batch: list[tuple[int, str]]):
    vectors = model.embed_documents([text for _, text in batch])
    if len(vectors) != len(batch):
        raise ValueError(f"model returned {len(vectors)} vectors for {len(batch)} texts")
    yield from ((doc_id, vector) for (doc_id, _), vector in zip(batch, vectors))


def _generate(
    documents_path: Path, model: EmbeddingModel, batch_size: int
) -> Iterator[tuple[int, np.ndarray]]:
    batch: list[tuple[int, str]] = []
    for _, document in iter_documents(documents_path):
        text = prepare_document_text(document)
        if not text:
            continue  # nothing to embed; counted by comparing with the corpus size
        batch.append((document["doc_id"], text))
        if len(batch) == batch_size:
            yield from _embed_batch(model, batch)
            batch = []
    if batch:
        yield from _embed_batch(model, batch)


def _report(records, progress: Callable[[int], None]):
    for count, record in enumerate(records, start=1):
        yield record
        progress(count)


def build_document_embeddings(
    documents_path: str | Path,
    output_directory: str | Path,
    model: EmbeddingModel,
    batch_size: int = 32,
    progress: Callable[[int], None] | None = None,
    corpus_generation_id: str = "base",
) -> int:
    """Embed every document with text; return the number of vectors written."""
    if batch_size < 1:
        raise ValueError("batch_size must be at least 1")
    if not isinstance(corpus_generation_id, str) or not corpus_generation_id:
        raise ValueError("corpus_generation_id must be a non-empty string")
    documents_path = Path(documents_path)
    if not documents_path.is_file():
        raise FileNotFoundError(f"processed documents not found: {documents_path.name}")
    records = _generate(documents_path, model, batch_size)
    if progress is not None:
        records = _report(records, progress)
    return save_embeddings(
        output_directory,
        records,
        model_name=model.name,
        model_version=model.version,
        dimension=model.dimension,
        extra={
            "text_preparation": TEXT_PREPARATION,
            "corpus_generation_id": corpus_generation_id,
        },
    )
