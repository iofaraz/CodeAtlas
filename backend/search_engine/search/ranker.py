"""TF-IDF ranking for retrieved search candidates."""

import math
from collections.abc import Mapping
from dataclasses import dataclass

from ..query import QueryTerm
from .candidate_retriever import CandidateDocument


@dataclass
class RankedDocument:
    """A candidate document and its relevance score."""

    doc_id: int
    score: float


class Ranker:
    """Rank candidate documents using weighted term frequency and IDF."""

    def __init__(
        self,
        title_weight: float = 3.0,
        body_weight: float = 1.0,
        tag_weight: float = 2.0,
        score_metadata_weight: float = 0.05,
        view_count_metadata_weight: float = 0.01,
    ) -> None:
        """Create a ranker with non-negative field weights."""
        self.title_weight = self._validate_weight("title_weight", title_weight)
        self.body_weight = self._validate_weight("body_weight", body_weight)
        self.tag_weight = self._validate_weight("tag_weight", tag_weight)
        self.score_metadata_weight = self._validate_weight(
            "score_metadata_weight", score_metadata_weight
        )
        self.view_count_metadata_weight = self._validate_weight(
            "view_count_metadata_weight", view_count_metadata_weight
        )

    @staticmethod
    def _validate_weight(name: str, weight: float) -> float:
        if isinstance(weight, bool) or not isinstance(weight, (int, float)):
            raise TypeError(f"{name} must be a non-negative number")
        if weight < 0 or (isinstance(weight, float) and not math.isfinite(weight)):
            raise ValueError(f"{name} must be a finite non-negative number")
        return float(weight)

    def rank(
        self,
        candidates: list[CandidateDocument],
        query_terms: list[QueryTerm],
        total_documents: int,
        limit: int | None = None,
        *,
        metadata_by_doc_id: Mapping[int, Mapping[str, int]] | None = None,
    ) -> list[RankedDocument]:
        """Score matching candidates and return them in descending score order."""
        if isinstance(total_documents, bool) or not isinstance(total_documents, int):
            raise TypeError("total_documents must be a positive integer")
        if total_documents <= 0:
            raise ValueError("total_documents must be a positive integer")
        if limit is not None:
            if isinstance(limit, bool) or not isinstance(limit, int):
                raise TypeError("limit must be None or a positive integer")
            if limit <= 0:
                raise ValueError("limit must be None or a positive integer")
        if not isinstance(candidates, list):
            raise TypeError("candidates must be a list of CandidateDocument instances")
        if any(not isinstance(candidate, CandidateDocument) for candidate in candidates):
            raise TypeError("candidates must contain only CandidateDocument instances")
        if not isinstance(query_terms, list):
            raise TypeError("query_terms must be a list of QueryTerm instances")
        if metadata_by_doc_id is not None and not isinstance(metadata_by_doc_id, Mapping):
            raise TypeError("metadata_by_doc_id must be a mapping or None")

        document_frequencies: dict[int, int] = {}
        for query_term in query_terms:
            if not isinstance(query_term, QueryTerm):
                raise TypeError("query_terms must contain only QueryTerm instances")
            frequency = query_term.document_frequency
            if isinstance(frequency, bool) or not isinstance(frequency, int):
                raise TypeError("document_frequency must be a positive integer")
            if frequency <= 0 or frequency > total_documents:
                raise ValueError(
                    "document_frequency must be positive and no greater than "
                    "total_documents"
                )
            document_frequencies[query_term.term_id] = frequency

        if not candidates or not query_terms:
            return []

        ranked_documents = []
        for candidate in candidates:
            score = 0.0
            has_matching_posting = False
            for match in candidate.matches:
                frequency = document_frequencies.get(match.term_id)
                if frequency is None:
                    continue
                has_matching_posting = True
                weighted_tf = (
                    self.title_weight * self._sublinear_tf(match.title_tf)
                    + self.body_weight * self._sublinear_tf(match.body_tf)
                    + self.tag_weight * self._sublinear_tf(match.tag_tf)
                )
                idf = math.log((total_documents + 1) / (frequency + 1)) + 1
                score += weighted_tf * idf
            if has_matching_posting:
                metadata = (metadata_by_doc_id or {}).get(candidate.doc_id, {})
                if not isinstance(metadata, Mapping):
                    raise TypeError("document ranking metadata must be a mapping")
                community_score = self._metadata_integer(metadata, "score")
                view_count = self._metadata_integer(metadata, "view_count")
                score += self.score_metadata_weight * math.copysign(
                    math.log1p(abs(community_score)), community_score
                )
                score += self.view_count_metadata_weight * math.log1p(view_count)
                ranked_documents.append(RankedDocument(candidate.doc_id, score))

        ranked_documents.sort(key=lambda result: (-result.score, result.doc_id))
        if limit is not None:
            return ranked_documents[:limit]
        return ranked_documents

    @staticmethod
    def _metadata_integer(metadata: Mapping[str, int], field: str) -> int:
        value = metadata.get(field, 0)
        if isinstance(value, bool) or not isinstance(value, int):
            raise TypeError(f"ranking metadata {field!r} must be an integer")
        if field == "view_count" and value < 0:
            raise ValueError("ranking metadata 'view_count' must be non-negative")
        return value

    @staticmethod
    def _sublinear_tf(term_frequency: int) -> float:
        """Saturate repeated terms so long documents cannot dominate by volume."""
        return 0.0 if term_frequency == 0 else 1.0 + math.log(term_frequency)
