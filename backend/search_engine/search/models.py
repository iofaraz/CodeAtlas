"""Public result models for CodeAtlas search."""

from dataclasses import dataclass


@dataclass
class SearchResult:
    """A ranked document hydrated with its searchable display fields."""

    doc_id: int
    score: float
    title: str
    body: str
    tags: list[str]


@dataclass
class SearchPageResult:
    """One page of ranked results and the total available result count."""

    results: list[SearchResult]
    total: int
