"""Resolve query terms against the indexing lexicon."""

from dataclasses import dataclass

from ..indexing.delta_lexicon import LexiconReader
from .query_processor import ProcessedQuery


@dataclass
class QueryTerm:
    """A query term and its lexicon statistics."""

    term: str
    term_id: int
    document_frequency: int


class LexiconLookup:
    """Look up unique query terms in a Lexicon."""

    def resolve(
        self, processed_query: ProcessedQuery, lexicon: LexiconReader
    ) -> list[QueryTerm]:
        """Return known unique query terms in their original order."""
        if not isinstance(processed_query, ProcessedQuery):
            raise TypeError("processed_query must be a ProcessedQuery")
        if not isinstance(lexicon, LexiconReader):
            raise TypeError("lexicon must implement the Lexicon read interface")

        query_terms = []
        for token in processed_query.unique_tokens:
            term_id = lexicon.get_term_id(token)
            if term_id is None:
                continue
            document_frequency = lexicon.get_document_frequency(term_id)
            if document_frequency is None:
                raise ValueError(
                    f"Lexicon has no document frequency for term_id {term_id}"
                )
            query_terms.append(
                QueryTerm(
                    term=token,
                    term_id=term_id,
                    document_frequency=document_frequency,
                )
            )
        return query_terms
