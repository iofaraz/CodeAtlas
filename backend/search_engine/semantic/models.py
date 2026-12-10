"""Phase 6 result type: the Phase 5 result plus the contract's ``source`` field."""
from __future__ import annotations

from dataclasses import dataclass

from ..search.models import SearchResult


@dataclass
class SemanticSearchResult(SearchResult):
    source: str = "semantic"
