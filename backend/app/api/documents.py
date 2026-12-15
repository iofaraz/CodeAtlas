"""Single-document JSON submission endpoints."""
from __future__ import annotations

import json
import logging
from threading import Lock

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from backend.search_engine.dynamic_state import (
    DynamicStateError,
    IdempotencyConflictError,
)
from backend.search_engine.indexing.generation_publication import PublicationError
from backend.search_engine.preprocessing.submission import (
    MAX_REQUEST_BYTES,
    SubmissionValidationError,
)
from backend.search_engine.submission_service import (
    DocumentIdConflictError,
    DocumentSubmissionService,
    SubmissionIndexingError,
)

router = APIRouter()
logger = logging.getLogger(__name__)
_SERVICE_LOCK = Lock()


def _error(
    status: int,
    code: str,
    message: str,
    *,
    field: str | None = None,
    operation_id: str | None = None,
    doc_id: int | None = None,
) -> JSONResponse:
    error = {"code": code, "message": message}
    if field is not None:
        error["field"] = field
    body: dict = {"error": error}
    if operation_id is not None:
        body["operation_id"] = operation_id
    if doc_id is not None:
        body["doc_id"] = doc_id
    return JSONResponse(body, status_code=status)


async def _read_bounded_body(request: Request) -> bytes:
    declared = request.headers.get("content-length")
    if declared is not None:
        try:
            declared_size = int(declared)
        except ValueError:
            declared_size = None
        if declared_size is not None and declared_size > MAX_REQUEST_BYTES:
            raise OverflowError

    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_REQUEST_BYTES:
            raise OverflowError
        chunks.append(chunk)
    return b"".join(chunks)


def _service_for_request(request: Request) -> DocumentSubmissionService:
    service = getattr(request.app.state, "submission_service", None)
    if service is not None:
        return service
    with _SERVICE_LOCK:
        service = getattr(request.app.state, "submission_service", None)
        if service is None:
            from .search import get_search_service

            search_service = get_search_service(request)
            publisher = search_service.generation_publisher
            if publisher is None:
                raise PublicationError("generation publication is not configured")
            service = DocumentSubmissionService(publisher.store, publisher)
            request.app.state.submission_service = service
    return service


async def _submit(request: Request, *, mode: str) -> JSONResponse:
    media_type = request.headers.get("content-type")
    if not media_type:
        return _error(415, "unsupported_media_type", "Content-Type must be application/json")
    parts = [part.strip() for part in media_type.split(";")]
    if parts[0].lower() != "application/json":
        return _error(415, "unsupported_media_type", "Content-Type must be application/json")
    for parameter in parts[1:]:
        if parameter.lower().startswith("charset=") and parameter.split("=", 1)[1].strip(" \"'").lower() != "utf-8":
            return _error(415, "unsupported_media_type", "JSON request charset must be UTF-8")

    try:
        raw_body = await _read_bounded_body(request)
    except OverflowError:
        return _error(413, "request_too_large", "Request body exceeds 128 KiB")
    except Exception:
        return _error(400, "invalid_json", "Request body could not be read")
    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return _error(400, "invalid_json", "Request body must be valid UTF-8 JSON")
    if not isinstance(payload, dict):
        return _error(400, "invalid_request_shape", "Request body must be a JSON object")

    try:
        service = _service_for_request(request)
        # Delta construction and publication perform CPU and file work. Keep
        # that work off the ASGI event loop so reads can continue while an
        # insertion is being indexed.
        outcome = await run_in_threadpool(service.submit, payload, mode=mode)
        response = JSONResponse(outcome.body, status_code=outcome.status_code)
        if outcome.status_code == 202:
            response.headers["Retry-After"] = "1"
        return response
    except SubmissionValidationError as error:
        return _error(422, "validation_error", str(error), field=error.field)
    except IdempotencyConflictError:
        return _error(409, "idempotency_key_reused", "Idempotency key was used for a different request")
    except DocumentIdConflictError:
        return _error(409, "document_id_conflict", "Reserved document ID conflicts with the current corpus")
    except SubmissionIndexingError as error:
        logger.warning(
            "document submission indexing failure operation_id=%s generation_id=%s category=%s state=%s",
            error.operation_id,
            error.generation_id or "unavailable",
            error.failure_category or "indexing_unavailable",
            "pending" if error.pending else "terminal",
        )
        code = "index_commit_failed"
        message = (
            "Document indexing is temporarily unavailable"
            if error.pending
            else "This operation failed; use a new idempotency key to start another attempt"
        )
        return _error(
            503,
            code,
            message,
            operation_id=error.operation_id,
            doc_id=error.document_id or None,
        )
    except (DynamicStateError, PublicationError, OSError) as error:
        logger.error(
            "document submission dependencies unavailable category=%s",
            type(error).__name__,
        )
        return _error(503, "index_unavailable", "Document indexing is unavailable")
    except Exception as error:
        logger.error(
            "document submission failed category=%s",
            type(error).__name__,
        )
        return _error(503, "index_commit_failed", "Document indexing could not be completed")


@router.post("/api/documents")
async def submit_document(request: Request):
    """Submit one canonical structured JSON document."""
    return await _submit(request, mode="structured")


@router.post("/api/documents/text")
async def submit_text_document(request: Request):
    """Submit a JSON text envelope whose ``text`` field maps to ``body``."""
    return await _submit(request, mode="text")
