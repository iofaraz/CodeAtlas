from functools import lru_cache

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.config import (
    configured_cors_origins,
    configured_data_root,
)
from .api.search import router as search_router
from .api.semantic_search import router as semantic_search_router
from .api.documents import router as documents_router
from backend.search_engine.autocomplete import GenerationAwareAutocompleteService
from backend.search_engine.autocomplete.router import build_autocomplete_router
from backend.search_engine.dynamic_state import DynamicStateStore
from backend.search_engine.indexing.generation_publication import GenerationPublisher
from backend.search_engine.query import QueryProcessor

@lru_cache(maxsize=1)
def get_autocomplete_service() -> GenerationAwareAutocompleteService:
    """Create one pointer-aware autocomplete provider per process."""
    root = configured_data_root()
    publisher = GenerationPublisher(DynamicStateStore(root))
    return GenerationAwareAutocompleteService(
        publisher,
        normalizer=QueryProcessor().normalize,
    )

def create_app() -> FastAPI:
    configured_data_root()  # Fail fast on an explicitly blank CODEATLAS_ROOT.
    application = FastAPI(
        title="CodeAtlas API",
        description="Navigate the World of Technical Knowledge",
        version="1.0.0",
    )
    application.add_middleware(
        CORSMiddleware,
        allow_origins=configured_cors_origins(),
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Accept", "Content-Type"],
    )
    application.state.search_service = None
    application.include_router(search_router)
    application.include_router(semantic_search_router)
    application.include_router(documents_router)
    application.include_router(build_autocomplete_router(get_autocomplete_service))
    return application


app = create_app()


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
