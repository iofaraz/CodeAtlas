"""Validated coverage metadata for one immutable semantic embedding set."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class SemanticCoverage:
    model_name: str
    model_version: str
    dimension: int
    embedding_generation_id: str
    active_generation_id: str
    covered_doc_ids: frozenset[int]
    pending_doc_ids: frozenset[int]

    @property
    def status(self) -> str:
        return "ready" if not self.pending_doc_ids else "pending_refresh"

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "model_name": self.model_name,
            "model_version": self.model_version,
            "dimension": self.dimension,
            "embedding_generation": self.embedding_generation_id,
            "active_generation": self.active_generation_id,
            "covered_document_count": len(self.covered_doc_ids),
            "pending_document_count": len(self.pending_doc_ids),
        }
