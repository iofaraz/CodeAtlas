"""Orchestration for durable, generation-published document submissions."""
from __future__ import annotations

import shutil
import logging
import uuid
from dataclasses import dataclass
from pathlib import Path

from .dynamic_state import (
    DynamicStateStore,
    OperationClaim,
)
from .indexing.delta_index import DeltaIndexBuilder
from .indexing.generation_publication import (
    GenerationPublisher,
    PublicationError,
    OperationWorkerLeaseLostError,
    StaleParentGenerationError,
    UnrecoverableGenerationArtifactsError,
)
from .preprocessing.pipeline import document_to_dict
from .preprocessing.submission import (
    PreparedSubmission,
    SubmissionMode,
    preprocess_prepared_submission,
    prepare_submission_content,
    validate_submission,
)

logger = logging.getLogger(__name__)


class SubmissionIndexingError(RuntimeError):
    """An accepted insertion could not yet be published safely."""

    def __init__(
        self,
        operation_id: str,
        document_id: int,
        *,
        pending: bool = True,
        generation_id: str | None = None,
        failure_category: str | None = None,
    ) -> None:
        super().__init__("document indexing is temporarily unavailable")
        self.operation_id = operation_id
        self.document_id = document_id
        self.pending = pending
        self.generation_id = generation_id
        self.failure_category = failure_category


class DocumentIdConflictError(RuntimeError):
    """A durable document reservation conflicts with the selected corpus."""


@dataclass(frozen=True)
class SubmissionOutcome:
    status_code: int
    body: dict


class DocumentSubmissionService:
    """Validate, reserve, build, and atomically publish one document."""

    def __init__(
        self,
        state: DynamicStateStore,
        publisher: GenerationPublisher,
        *,
        builder: DeltaIndexBuilder | None = None,
        max_rebases: int = 4,
    ) -> None:
        if publisher.store.database_path != state.database_path:
            raise ValueError("submission state and publisher must share one SQLite database")
        if isinstance(max_rebases, bool) or not isinstance(max_rebases, int) or max_rebases < 1:
            raise ValueError("max_rebases must be a positive integer")
        self.state = state
        self.publisher = publisher
        self.builder = builder or DeltaIndexBuilder()
        self.max_rebases = max_rebases

    @classmethod
    def for_root(cls, data_root: str | Path) -> "DocumentSubmissionService":
        state = DynamicStateStore(data_root)
        return cls(state, GenerationPublisher(state))

    def submit(self, payload: object, *, mode: SubmissionMode = "structured") -> SubmissionOutcome:
        submission = validate_submission(payload, mode=mode)
        prepared = prepare_submission_content(submission)
        claim = self.state.claim_submission(
            prepared, idempotency_key=submission.idempotency_key
        )
        if claim.state == "duplicate":
            return SubmissionOutcome(200, self._duplicate_response(claim))
        if claim.state == "published":
            return SubmissionOutcome(200, self._published_response(claim))
        if claim.state == "failed":
            raise SubmissionIndexingError(
                claim.operation_id, claim.document_id or 0, pending=False
            )
        if claim.document_id is None:
            raise PublicationError("pending submission has no reserved document ID")

        with self.state.operation_worker(claim.operation_id) as worker_lease:
            if not worker_lease:
                current = self.state.get_operation(claim.operation_id)
                if current.state == "published":
                    return SubmissionOutcome(200, self._published_response(current))
                if current.state == "duplicate":
                    return SubmissionOutcome(200, self._duplicate_response(current))
                return SubmissionOutcome(202, self._pending_response(current, duplicate=claim.duplicate))
            current = self.state.get_operation(claim.operation_id)
            if current.state == "published":
                return SubmissionOutcome(200, self._published_response(current))
            try:
                generation_id = self._publish_pending(
                    current, prepared, worker_lease.lease_id
                )
            except SubmissionIndexingError:
                raise
            except DocumentIdConflictError:
                raise
            except Exception as error:
                now = self.state.get_operation(claim.operation_id)
                if now.state == "published":
                    return SubmissionOutcome(200, self._published_response(now))
                existing = self.publisher.unpublished_operation_generation(
                    claim.operation_id
                )
                raise SubmissionIndexingError(
                    claim.operation_id,
                    claim.document_id,
                    generation_id=existing[0] if existing else None,
                    failure_category=type(error).__name__,
                ) from error

            completed = self.state.get_operation(claim.operation_id)
            body = self._published_response(completed)
            if generation_id:
                body["generation_id"] = generation_id
            if claim.duplicate:
                body["duplicate"] = True
                body["duplicate_of"] = claim.duplicate_of or claim.document_id
                body["status"] = "duplicate"
                return SubmissionOutcome(200, body)
            return SubmissionOutcome(201 if claim.created and not claim.replayed else 200, body)

    def _publish_pending(
        self,
        operation: OperationClaim,
        prepared: PreparedSubmission,
        worker_lease_id: str,
    ) -> str:
        for _attempt in range(self.max_rebases):
            current = self.state.get_operation(operation.operation_id)
            if current.state == "published":
                return str((current.response or {}).get("generation_id", ""))
            existing = self.publisher.unpublished_operation_generation(operation.operation_id)
            if existing is not None:
                generation_id, parent_id, _status = existing
                try:
                    parent = self.publisher.load_generation(parent_id)
                    recovered = self.publisher.resume_unpublished(
                        generation_id,
                        parent_generation=parent,
                        response_metadata=self._response_metadata(),
                        worker_lease_id=worker_lease_id,
                    )
                    logger.info(
                        "content publication recovery succeeded operation_id=%s generation_id=%s",
                        operation.operation_id,
                        recovered.generation_id,
                    )
                    return recovered.generation_id
                except StaleParentGenerationError:
                    self.publisher.abandon_stale_unpublished(
                        generation_id, worker_lease_id=worker_lease_id
                    )
                    continue
                except UnrecoverableGenerationArtifactsError as error:
                    recovery = self.publisher.fail_unrecoverable_unpublished(
                        generation_id,
                        operation_id=operation.operation_id,
                        expected_parent_generation_id=parent_id,
                        worker_lease_id=worker_lease_id,
                        reason=str(error),
                    )
                    if recovery == "failed":
                        raise SubmissionIndexingError(
                            operation.operation_id,
                            operation.document_id or 0,
                            pending=False,
                            generation_id=generation_id,
                            failure_category="unrecoverable_staged_artifacts",
                        ) from error
                    if recovery == "already_published":
                        current = self.state.get_operation(operation.operation_id)
                        if current.state == "published":
                            return str((current.response or {}).get("generation_id", generation_id))
                        raise PublicationError(
                            "generation is active but its operation state is inconsistent"
                        ) from error
                    if recovery == "already_failed":
                        raise SubmissionIndexingError(
                            operation.operation_id,
                            operation.document_id or 0,
                            pending=False,
                            generation_id=generation_id,
                            failure_category="operation_already_failed",
                        ) from error
                    if recovery == "stale_parent":
                        self.publisher.abandon_stale_unpublished(
                            generation_id, worker_lease_id=worker_lease_id
                        )
                        continue
                    if recovery == "lease_lost":
                        raise OperationWorkerLeaseLostError(
                            "recovery lost its operation worker lease"
                        ) from error
                    raise PublicationError(
                        f"unrecognized unpublished-generation recovery outcome: {recovery}"
                    ) from error

            with self.publisher.capture_snapshot() as parent:
                if parent is None:
                    raise PublicationError("generation publisher returned no snapshot")
                document = document_to_dict(
                    preprocess_prepared_submission(prepared, doc_id=operation.document_id)
                )
                terms = set(
                    document["title_tokens"]
                    + document["body_tokens"]
                    + document["tag_tokens"]
                )
                reservations = self.state.reserve_term_ids(terms)
                generation_id = f"submission-{uuid.uuid4().hex}"
                staging = (
                    self.state.data_root / "state" / "staging" / generation_id
                )
                try:
                    staged = self.builder.build(
                        [document],
                        reserved_term_ids=reservations,
                        parent_generation=parent,
                        generation_id=generation_id,
                        output_staging_directory=staging,
                    )
                    # Fail before content publication when the active LSA
                    # artifact is corrupt; publication itself remains
                    # semantically pending until the new artifact is committed.
                    self._precheck_semantic_model(document)
                    published = self.publisher.publish(
                        staged,
                        operation_id=operation.operation_id,
                        expected_parent_generation_id=parent.generation_id,
                        response_metadata=self._response_metadata(),
                        worker_lease_id=worker_lease_id,
                    )
                    if self._publish_incremental_semantic():
                        self.state.update_published_operation_response(
                            operation.operation_id,
                            self._response_metadata(semantic_ready=True),
                        )
                    return published.generation_id
                except ValueError as error:
                    message = str(error).lower()
                    if "document id" in message and ("conflict" in message or "duplicate" in message):
                        raise DocumentIdConflictError from error
                    if staging.exists():
                        shutil.rmtree(staging, ignore_errors=True)
                    raise
                except StaleParentGenerationError:
                    existing = self.publisher.unpublished_operation_generation(
                        operation.operation_id
                    )
                    if existing is not None:
                        self.publisher.abandon_stale_unpublished(
                            existing[0], worker_lease_id=worker_lease_id
                        )
                    elif staging.exists():
                        shutil.rmtree(staging, ignore_errors=True)
                    continue
                except Exception:
                    # If SQLite recorded publication intent, preserve its staged
                    # artifacts for retry/recovery. Untracked staging is invisible
                    # and can be removed safely.
                    if (
                        self.publisher.unpublished_operation_generation(operation.operation_id)
                        is None
                        and staging.exists()
                    ):
                        shutil.rmtree(staging, ignore_errors=True)
                    raise
        raise SubmissionIndexingError(
            operation.operation_id,
            operation.document_id or 0,
            failure_category="stale_parent_rebase_limit",
        )

    def _precheck_semantic_model(self, document: dict) -> bool:
        from .semantic.lsa_model import LsaModel
        from .semantic.refresh import resolve_active_semantic_directory

        semantic_source = resolve_active_semantic_directory(self.publisher)
        if semantic_source is None:
            return False
        # Validate the persisted fitted model before content publication. The
        # incremental artifact builder embeds this document exactly once after
        # publication; embedding here as well needlessly doubles that work.
        LsaModel.load(semantic_source)
        return True

    def _publish_incremental_semantic(self) -> bool:
        from .indexing.generation_publication import StaleSemanticSourceError
        from .semantic.refresh import (
            SemanticRefreshError,
            build_incremental_lsa_update,
            resolve_active_semantic_directory,
        )

        if resolve_active_semantic_directory(self.publisher) is None:
            return False
        for _attempt in range(self.max_rebases):
            semantic_staging = (
                self.state.data_root / "state" / "staging" / f"semantic-{uuid.uuid4().hex}"
            )
            try:
                manifest = build_incremental_lsa_update(self.publisher, semantic_staging)
                if manifest is None:
                    return False
                self.publisher.publish_semantic_refresh(semantic_staging)
                return True
            except (StaleSemanticSourceError, SemanticRefreshError) as error:
                if semantic_staging.exists():
                    shutil.rmtree(semantic_staging, ignore_errors=True)
                if "advanced" in str(error).lower() or isinstance(error, StaleSemanticSourceError):
                    continue
                logger.exception("incremental semantic publication failed")
                return False
            except Exception:
                if semantic_staging.exists():
                    shutil.rmtree(semantic_staging, ignore_errors=True)
                logger.exception("incremental semantic publication failed")
                return False
        return False

    @staticmethod
    def _response_metadata(*, semantic_ready: bool = False) -> dict:
        if semantic_ready:
            return {
                "duplicate": False,
                "search_visibility": {
                    "keyword": "ready",
                    "autocomplete": "ready",
                    "semantic": "ready",
                    "hybrid": "ready",
                },
                "semantic_refresh": {"status": "ready"},
            }
        return {
            "duplicate": False,
            "search_visibility": {
                "keyword": "ready",
                "autocomplete": "ready",
                "semantic": "pending_full_lsa_refresh",
                "hybrid": "partial_keyword_and_stale_semantic",
            },
            "semantic_refresh": {"status": "pending"},
        }

    @staticmethod
    def _published_response(claim: OperationClaim) -> dict:
        response = dict(claim.response or {})
        response.setdefault("operation_id", claim.operation_id)
        response.setdefault("doc_id", claim.document_id)
        response.setdefault("status", "indexed")
        if "generation_id" not in response and "generation" in response:
            response["generation_id"] = response["generation"]
        response.setdefault("duplicate", False)
        response.setdefault("search_visibility", {
            "keyword": "ready",
            "autocomplete": "ready",
            "semantic": "pending_full_lsa_refresh",
            "hybrid": "partial_keyword_and_stale_semantic",
        })
        response.setdefault("semantic_refresh", {"status": "pending"})
        return response

    def _duplicate_response(self, claim: OperationClaim) -> dict:
        response = dict(claim.response or {})
        response.update({
            "operation_id": claim.operation_id,
            "doc_id": claim.duplicate_of or claim.document_id,
            "status": "duplicate",
            "duplicate": True,
            "duplicate_of": claim.duplicate_of or claim.document_id,
            "generation_id": self.publisher.active_generation_id(),
        })
        return response

    @staticmethod
    def _pending_response(claim: OperationClaim, *, duplicate: bool = False) -> dict:
        return {
            "operation_id": claim.operation_id,
            "doc_id": claim.document_id,
            "status": "pending",
            "duplicate": duplicate,
            "search_visibility": {
                "keyword": "pending",
                "autocomplete": "pending",
                "semantic": "pending_full_lsa_refresh",
            },
        }
