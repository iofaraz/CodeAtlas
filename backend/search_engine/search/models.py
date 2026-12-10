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
