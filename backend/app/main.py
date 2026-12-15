from functools import lru_cache
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.concurrency import run_in_threadpool

from backend.config import (
    configured_cors_origins,
    configured_data_root,
)
from .api.search import build_search_service, router as search_router
from .api.semantic_search import router as semantic_search_router
from .api.documents import router as documents_router
from backend.search_engine.autocomplete import GenerationAwareAutocompleteService
from backend.search_engine.autocomplete.router import build_autocomplete_router
from backend.search_engine.query import QueryProcessor
from backend.app.runtime import get_generation_publisher

logger = logging.getLogger(__name__)

@lru_cache(maxsize=1)
def get_autocomplete_service() -> GenerationAwareAutocompleteService:
    """Create one pointer-aware autocomplete provider per process."""
    root = configured_data_root()
    publisher = get_generation_publisher(root)
    return GenerationAwareAutocompleteService(
        publisher,
        normalizer=QueryProcessor().normalize,
    )


@asynccontextmanager
async def _lifespan(_application):
    """Load query-time resources before the app starts accepting traffic."""
    try:
        service = await run_in_threadpool(get_autocomplete_service)
        await run_in_threadpool(service.suggest, "", limit=5)
    except Exception:
        # Keep health available if optional autocomplete artifacts are absent.
        logger.exception("autocomplete startup warm-up failed")
    try:
        search_service = await run_in_threadpool(build_search_service)
        _application.state.search_service = search_service
    except Exception:
        # A missing or invalid keyword index should not prevent health from
        # starting; search dependencies report their usual request errors.
        logger.exception("keyword search startup warm-up failed")
        search_service = None
    if search_service is not None:
        try:
            from .api.semantic_search import build_semantic_retriever

            def warm_semantic():
                retriever = build_semantic_retriever(search_service)
                with search_service.capture_generation_snapshot() as snapshot:
                    retriever.coverage_for(snapshot)
                return retriever

            _application.state.semantic_retriever = await run_in_threadpool(warm_semantic)
        except Exception:
            # Semantic files are optional for keyword-only deployments. The
            # semantic route will return its normal unavailable response.
            logger.exception("semantic search startup warm-up failed")
    yield


def create_app() -> FastAPI:
    configured_data_root()  # Fail fast on an explicitly blank CODEATLAS_ROOT.
    application = FastAPI(
        title="CodeAtlas API",
        description="Navigate the World of Technical Knowledge",
        version="1.0.0",
        lifespan=_lifespan,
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

    @application.get("/")
    def home():
        return {"message": "Welcome to CodeAtlas!", "status": "API is running"}

    @application.get("/health")
    def health_check():
        return {"status": "healthy"}

    return application


app = create_app()
