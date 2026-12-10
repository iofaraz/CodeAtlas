"""Query tokenization and term deduplication."""

from dataclasses import dataclass

from ..preprocessing.normalizer import normalize_text
from ..preprocessing.tokenizer import tokenize


@dataclass
class ProcessedQuery:
    """A raw query with its ordered tokens and unique terms."""

    raw_query: str
    tokens: list[str]
    unique_tokens: list[str]


class QueryProcessor:
    """Prepare a query using the project's shared tokenizer."""

    def normalize(self, query: str) -> str:
        """Normalize prefix text, applying the tokenizer's technical spacing rules."""
        if not isinstance(query, str):
            raise TypeError("query must be a string")
        normalized = normalize_text(query)
        tokens = tokenize(normalized)
        compact = "".join(normalized.split())
        if len(tokens) == 1 and tokens[0] == compact:
            return tokens[0]
        return normalized

    def process(self, query: str) -> ProcessedQuery:
        """Tokenize a string query and collect unique terms in first-use order."""
        if not isinstance(query, str):
            raise TypeError("query must be a string")

        tokens = tokenize(query)
        unique_tokens = list(dict.fromkeys(tokens))
        return ProcessedQuery(
            raw_query=query,
            tokens=tokens,
            unique_tokens=unique_tokens,
        )
