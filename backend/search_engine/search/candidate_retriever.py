"""Retrieve candidate documents from the barrel-backed inverted index."""

from dataclasses import dataclass

from ..indexing.barrels import BarrelMetadata, BarrelStorage
from ..query import QueryTerm


@dataclass
class CandidatePosting:
    """A query-term posting for one candidate document."""

    term_id: int
    title_tf: int
    body_tf: int
    tag_tf: int


@dataclass
class CandidateDocument:
    """A document matched by one or more query terms."""

    doc_id: int
    matches: list[CandidatePosting]


class CandidateRetriever:
    """Collect matching postings for a set of query terms."""

    def retrieve(
        self,
        query_terms: list[QueryTerm],
        storage: BarrelStorage,
        metadata: BarrelMetadata,
    ) -> list[CandidateDocument]:
        """Return ordered candidate documents and their matching postings."""
        if not isinstance(query_terms, list):
            raise TypeError("query_terms must be a list of QueryTerm instances")
        if any(not isinstance(query_term, QueryTerm) for query_term in query_terms):
            raise TypeError("query_terms must contain only QueryTerm instances")
        load_barrels_for_terms = getattr(storage, "load_barrels_for_terms", None)
        if not callable(load_barrels_for_terms):
            raise TypeError("storage must provide load_barrels_for_terms")
        if metadata is None:
            raise TypeError("metadata must be a BarrelMetadata instance")
        if not query_terms:
            return []

        term_ids = list(dict.fromkeys(query_term.term_id for query_term in query_terms))
        requested_term_ids = set(term_ids)
        loaded_barrels = load_barrels_for_terms(term_ids, metadata)

        document_matches: dict[int, dict[int, CandidatePosting]] = {}
        for records in loaded_barrels.values():
            for record in records:
                term_id = record["term_id"]
                if term_id not in requested_term_ids:
                    continue
                for posting in record["postings"]:
                    doc_id = posting["doc_id"]
                    matches = document_matches.setdefault(doc_id, {})
                    if term_id not in matches:
                        matches[term_id] = CandidatePosting(
                            term_id=term_id,
                            title_tf=posting["title_tf"],
                            body_tf=posting["body_tf"],
                            tag_tf=posting["tag_tf"],
                        )

        return [
            CandidateDocument(
                doc_id=doc_id,
                matches=[
                    document_matches[doc_id][term_id]
                    for term_id in sorted(document_matches[doc_id])
                ],
            )
            for doc_id in sorted(document_matches)
        ]
