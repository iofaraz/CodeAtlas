"""Process-local shared runtime resources for the configured data root."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from threading import RLock

from backend.search_engine.dynamic_state import DynamicStateStore
from backend.search_engine.indexing.generation_publication import GenerationPublisher

_publisher_init_lock = RLock()


@lru_cache(maxsize=8)
def _publisher_for_root(root: str) -> GenerationPublisher:
    """Share state validation and immutable generation snapshots per root."""
    return GenerationPublisher(DynamicStateStore(Path(root)))


def get_generation_publisher(data_root: str | Path) -> GenerationPublisher:
    """Return the process-wide publisher for one resolved CodeAtlas root."""
    # functools.lru_cache keeps its data structure thread-safe, but allows two
    # threads to execute a cache miss concurrently. Publisher construction
    # validates the corpus and initializes SQLite, so make first access a
    # single-flight operation per process.
    with _publisher_init_lock:
        return _publisher_for_root(str(Path(data_root).expanduser().resolve()))
