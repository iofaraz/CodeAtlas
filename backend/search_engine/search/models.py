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
    source_url: str | None = None
    author_display_name: str | None = None
    author_profile_url: str | None = None


@dataclass
class SearchPageResult:
    """One page of ranked results and the total available result count."""

    results: list[SearchResult]
    total: int
