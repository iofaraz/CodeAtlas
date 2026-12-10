"""FastAPI endpoint for prefix suggestions."""

from collections.abc import Callable

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel


class AutocompleteResponse(BaseModel):
    query: str
    suggestions: list[str]


def build_autocomplete_router(get_service: Callable):
    router = APIRouter()

    @router.get("/api/autocomplete", response_model=AutocompleteResponse)
    def autocomplete(
        q: str = Query(..., max_length=100),
        limit: int = Query(5, ge=1, le=50),
    ) -> AutocompleteResponse:
        try:
            service = get_service()
        except Exception as error:
            raise HTTPException(status_code=503, detail="autocomplete is not available") from error
        try:
            return AutocompleteResponse(query=q, suggestions=service.suggest(q, limit))
        except Exception as error:
            raise HTTPException(status_code=500, detail="autocomplete request failed") from error

    return router
