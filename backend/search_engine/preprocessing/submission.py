"""Validation and Phase 2 preprocessing for user-submitted documents.

The incoming schema deliberately excludes ``doc_id`` and all derived index
fields. A caller assigns an ID through the separate ID-allocation layer and
passes that trusted ID to :func:`preprocess_submission`.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from .document import Document
from .html_cleaner import clean_html
from .normalizer import normalize_text
from .pipeline import _build_document, document_to_dict
from .tokenizer import tokenize

MAX_REQUEST_BYTES = 128 * 1024
MAX_TITLE_LENGTH = 300
MAX_BODY_BYTES = 100_000
MAX_TAGS = 20
MAX_TAG_LENGTH = 50
MAX_IDEMPOTENCY_KEY_LENGTH = 128

SubmissionMode = Literal["structured", "text"]
_RFC3339_PATTERN = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$"
)

_COMMON_FIELDS = {"tags", "metadata", "idempotency_key"}
_STRUCTURED_FIELDS = _COMMON_FIELDS | {"title", "body"}
_TEXT_FIELDS = _COMMON_FIELDS | {"title", "text"}
_METADATA_FIELDS = {
    "score",
    "view_count",
    "creation_date",
    "accepted_answer_id",
}
_FORBIDDEN_FIELDS = {
    "doc_id",
    "document_id",
    "title_tokens",
    "body_tokens",
    "tag_tokens",
    "tokens",
    "normalized_title",
    "normalized_body",
    "normalized_text",
    "document_length",
    "document_length_words",
    "title_word_count",
    "body_word_count",
    "term_id",
    "term_ids",
    "term_to_id",
    "id_to_term",
    "title_tf",
    "body_tf",
    "tag_tf",
    "term_frequencies",
    "embedding",
    "embeddings",
    "vector",
    "vectors",
    "generation",
    "generation_id",
    "index",
    "index_metadata",
    "postings",
    "forward_record",
}


class SubmissionValidationError(ValueError):
    """Incoming submission does not match the document contract."""

    def __init__(self, message: str, field: str | None = None) -> None:
        super().__init__(message)
        self.field = field


@dataclass(frozen=True)
class DocumentSubmission:
    """Validated client fields before a server-assigned document ID exists."""

    title: str
    body: str
    tags: tuple[str, ...]
    score: int = 0
    view_count: int = 0
    creation_date: str | None = None
    accepted_answer_id: int | None = None
    idempotency_key: str | None = None


@dataclass(frozen=True)
class PreparedSubmission:
    """Cleaned, normalized submission content ready for allocation/indexing."""

    title: str
    body: str
    normalized_title: str
    normalized_body: str
    tags: tuple[str, ...]
    score: int
    view_count: int
    creation_date: str | None
    accepted_answer_id: int | None
    idempotency_key: str | None


def parse_submission_json(
    raw_body: bytes | bytearray | memoryview,
    *,
    mode: SubmissionMode = "structured",
) -> DocumentSubmission:
    """Decode a bounded JSON request body and validate its selected schema."""
    if not isinstance(raw_body, (bytes, bytearray, memoryview)):
        raise TypeError("raw_body must be bytes-like")
    if len(raw_body) > MAX_REQUEST_BYTES:
        raise SubmissionValidationError(
            f"request body exceeds {MAX_REQUEST_BYTES} bytes", "body"
        )
    try:
        payload = json.loads(bytes(raw_body).decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise SubmissionValidationError("request body must be valid UTF-8 JSON") from error
    return validate_submission(payload, mode=mode)


def validate_submission(
    payload: object,
    *,
    mode: SubmissionMode = "structured",
) -> DocumentSubmission:
    """Validate a decoded request mapping without accepting server-owned data."""
    if mode not in ("structured", "text"):
        raise ValueError("mode must be 'structured' or 'text'")
    if not isinstance(payload, dict):
        raise SubmissionValidationError("request JSON must be an object")
    if any(not isinstance(key, str) for key in payload):
        raise SubmissionValidationError("request object field names must be strings")

    allowed = _STRUCTURED_FIELDS if mode == "structured" else _TEXT_FIELDS
    supplied = set(payload)
    forbidden = supplied & _FORBIDDEN_FIELDS
    if forbidden:
        field = sorted(forbidden)[0]
        raise SubmissionValidationError(
            f"field '{field}' is server-owned and must not be supplied", field
        )
    unknown = supplied - allowed
    if unknown:
        field = sorted(unknown)[0]
        raise SubmissionValidationError(f"unknown field '{field}'", field)

    title = _required_string(payload, "title")
    title = title.strip()
    if not title:
        raise SubmissionValidationError("title must not be empty", "title")
    if len(title) > MAX_TITLE_LENGTH:
        raise SubmissionValidationError(
            f"title must be at most {MAX_TITLE_LENGTH} characters", "title"
        )

    content_field = "body" if mode == "structured" else "text"
    body = _required_string(payload, content_field)
    if _utf8_length(body, content_field) > MAX_BODY_BYTES:
        raise SubmissionValidationError(
            f"{content_field} must be at most {MAX_BODY_BYTES} UTF-8 bytes",
            content_field,
        )

    tags = _validate_tags(payload.get("tags", []))
    metadata = payload.get("metadata", {})
    score, view_count, creation_date, accepted_answer_id = _validate_metadata(metadata)
    idempotency_key = _validate_idempotency_key(payload.get("idempotency_key"))

    return DocumentSubmission(
        title=title,
        body=body,
        tags=tags,
        score=score,
        view_count=view_count,
        creation_date=creation_date,
        accepted_answer_id=accepted_answer_id,
        idempotency_key=idempotency_key,
    )


def preprocess_submission(
    submission: DocumentSubmission,
    *,
    doc_id: int,
) -> Document:
    """Apply existing Phase 2 cleaning/tokenization and return a ``Document``.

    ``doc_id`` is an internal, trusted value supplied after ID allocation; it
    is not read from or accepted as part of the client submission.
    """
    prepared = prepare_submission_content(submission)
    return preprocess_prepared_submission(prepared, doc_id=doc_id)


def prepare_submission_content(submission: DocumentSubmission) -> PreparedSubmission:
    """Clean and normalize once, before an ID reservation is made.

    The prepared value can be fingerprinted by the durable state layer. Pass
    that same value to :func:`preprocess_prepared_submission` after allocation
    to avoid repeating HTML cleaning or validation.
    """
    if not isinstance(submission, DocumentSubmission):
        raise TypeError("submission must be a validated DocumentSubmission")

    title = clean_html(submission.title)
    body = clean_html(submission.body)
    normalized_title = normalize_text(title)
    normalized_body = normalize_text(body)
    if not normalized_title:
        raise SubmissionValidationError(
            "title must not be empty after cleaning and normalization", "title"
        )
    if not normalized_body:
        raise SubmissionValidationError(
            "body must not be empty after cleaning and normalization", "body"
        )
    # Reject tokenless content before reserving an ID. Token generation itself
    # remains in the shared Phase 2 document builder after allocation.
    if not tokenize(title) and not tokenize(body) and not any(submission.tags):
        raise SubmissionValidationError(
            "submission must contain searchable title, body, or tag content"
        )
    return PreparedSubmission(
        title=title,
        body=body,
        normalized_title=normalized_title,
        normalized_body=normalized_body,
        tags=submission.tags,
        score=submission.score,
        view_count=submission.view_count,
        creation_date=submission.creation_date,
        accepted_answer_id=submission.accepted_answer_id,
        idempotency_key=submission.idempotency_key,
    )


def preprocess_prepared_submission(
    submission: PreparedSubmission,
    *,
    doc_id: int,
) -> Document:
    """Attach a trusted server ID and build the existing Phase 2 Document."""
    if not isinstance(submission, PreparedSubmission):
        raise TypeError("submission must be a prepared PreparedSubmission")
    if isinstance(doc_id, bool) or not isinstance(doc_id, int) or doc_id <= 0:
        raise ValueError("doc_id must be a positive integer")

    # The API contract stores submission tags normalized. The XML pipeline
    # keeps its source tags unchanged, while both paths share tag tokenization
    # and all title/body-derived fields in _build_document.
    tags = list(submission.tags)
    document = _build_document(
        doc_id=doc_id,
        title=submission.title,
        body=submission.body,
        tags=tags,
        score=submission.score,
        view_count=submission.view_count,
        creation_date=submission.creation_date,
        accepted_answer_id=submission.accepted_answer_id,
    )
    return document


def preprocess_submission_dict(
    submission: DocumentSubmission,
    *,
    doc_id: int,
) -> dict[str, Any]:
    """Return the existing serialized processed-document contract."""
    return document_to_dict(preprocess_submission(submission, doc_id=doc_id))


def _required_string(payload: dict[str, Any], field: str) -> str:
    value = payload.get(field)
    if not isinstance(value, str):
        raise SubmissionValidationError(f"{field} must be a string", field)
    return value


def _validate_tags(value: object) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise SubmissionValidationError("tags must be an array", "tags")
    if len(value) > MAX_TAGS:
        raise SubmissionValidationError(f"tags must contain at most {MAX_TAGS} items", "tags")
    normalized: list[str] = []
    for index, tag in enumerate(value):
        field = f"tags[{index}]"
        if not isinstance(tag, str):
            raise SubmissionValidationError(f"{field} must be a string", field)
        cleaned = tag.strip()
        if not cleaned:
            raise SubmissionValidationError(f"{field} must not be empty", field)
        if len(cleaned) > MAX_TAG_LENGTH:
            raise SubmissionValidationError(
                f"{field} must be at most {MAX_TAG_LENGTH} characters", field
            )
        canonical = normalize_text(cleaned)
        if not canonical:
            raise SubmissionValidationError(f"{field} must not be empty", field)
        if canonical in normalized:
            raise SubmissionValidationError(
                f"duplicate tag after normalization: {canonical!r}", field
            )
        normalized.append(canonical)
    return tuple(normalized)


def _validate_metadata(value: object) -> tuple[int, int, str | None, int | None]:
    if not isinstance(value, dict):
        raise SubmissionValidationError("metadata must be an object", "metadata")
    unknown = set(value) - _METADATA_FIELDS
    if unknown:
        field = f"metadata.{sorted(unknown)[0]}"
        raise SubmissionValidationError(f"unknown field '{field}'", field)

    score = _optional_integer(value, "score", default=0)
    view_count = _optional_integer(value, "view_count", default=0)
    if view_count < 0:
        raise SubmissionValidationError("view_count must be non-negative", "metadata.view_count")

    creation_date = value.get("creation_date")
    if creation_date is not None:
        if not isinstance(creation_date, str):
            raise SubmissionValidationError(
                "creation_date must be an RFC 3339 string", "metadata.creation_date"
            )
        if not _RFC3339_PATTERN.fullmatch(creation_date):
            raise SubmissionValidationError(
                "creation_date must be an RFC 3339 string", "metadata.creation_date"
            )
        try:
            parsed = datetime.fromisoformat(creation_date.replace("Z", "+00:00"))
        except ValueError as error:
            raise SubmissionValidationError(
                "creation_date must be an RFC 3339 string", "metadata.creation_date"
            ) from error
        if parsed.tzinfo is None or "T" not in creation_date:
            raise SubmissionValidationError(
                "creation_date must include a time-zone offset", "metadata.creation_date"
            )

    accepted_answer_id = value.get("accepted_answer_id")
    if accepted_answer_id is not None:
        if (
            isinstance(accepted_answer_id, bool)
            or not isinstance(accepted_answer_id, int)
            or accepted_answer_id <= 0
        ):
            raise SubmissionValidationError(
                "accepted_answer_id must be a positive integer",
                "metadata.accepted_answer_id",
            )
    return score, view_count, creation_date, accepted_answer_id


def _optional_integer(payload: dict[str, Any], field: str, *, default: int) -> int:
    value = payload.get(field, default)
    if isinstance(value, bool) or not isinstance(value, int):
        raise SubmissionValidationError(f"{field} must be an integer", f"metadata.{field}")
    return value


def _validate_idempotency_key(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise SubmissionValidationError("idempotency_key must be a string", "idempotency_key")
    if not value or len(value) > MAX_IDEMPOTENCY_KEY_LENGTH:
        raise SubmissionValidationError(
            f"idempotency_key must contain 1 to {MAX_IDEMPOTENCY_KEY_LENGTH} characters",
            "idempotency_key",
        )
    if any(not (0x20 <= ord(char) <= 0x7E) for char in value):
        raise SubmissionValidationError(
            "idempotency_key must contain printable ASCII characters",
            "idempotency_key",
        )
    return value


def _utf8_length(value: str, field: str) -> int:
    try:
        return len(value.encode("utf-8"))
    except UnicodeEncodeError as error:
        raise SubmissionValidationError(
            f"{field} must contain valid Unicode text", field
        ) from error
