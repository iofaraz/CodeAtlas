
import os
from functools import lru_cache
from pathlib import Path

from fastapi import FastAPI

from .api.search import router as search_router
from .api.semantic_search import router as semantic_search_router
from backend.search_engine.autocomplete import AutocompleteService
from backend.search_engine.autocomplete.router import build_autocomplete_router
from backend.search_engine.query import QueryProcessor

PROJECT_ROOT = Path(__file__).resolve().parents[2]


@lru_cache(maxsize=1)
def get_autocomplete_service() -> AutocompleteService:
    """Load the Lexicon-backed Trie on first autocomplete request, once per process."""
    configured = os.environ.get("CODEATLAS_ROOT")
    root = (Path(configured).expanduser() if configured else PROJECT_ROOT).resolve()
    return AutocompleteService.from_lexicon(
        root / "indexes" / "lexicon" / "lexicon.jsonl",
        normalizer=QueryProcessor().normalize,
    )

app = FastAPI(
    title="CodeAtlas API",
    description="Navigate the World of Technical Knowledge",
    version="1.0.0"
)
app.state.search_service = None
app.include_router(search_router)
app.include_router(semantic_search_router)
app.include_router(build_autocomplete_router(get_autocomplete_service))


@app.get("/")
def home():
    return {
        "message": "Welcome to CodeAtlas!",
        "status": "API is running"
    }


@app.get("/health")
def health_check():
    return {
        "status": "healthy"
    }
