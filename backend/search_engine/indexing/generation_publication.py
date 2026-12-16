"""SQLite-authoritative publication and read leases for dynamic generations.

Generation directories are immutable artifacts. Their existence never makes
them visible; the active_generation row in DynamicStateStore's database does.
"""

from __future__ import annotations

import hashlib
import copy
import os
import re
import shutil
import sqlite3
import threading
import time
import uuid
from collections import OrderedDict
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from ..dynamic_state import (
    DynamicStateStore,
    DynamicStateError,
    InvalidStateInputError,
)
from .delta_index import (
    GENERATION_MANIFEST_FILENAME,
    DeltaGenerationSnapshot,
)


class PublicationError(DynamicStateError):
    """Generation cannot safely be published or loaded."""


class StaleParentGenerationError(PublicationError):
    """The active generation advanced after this child was built."""


class UnrecoverableGenerationArtifactsError(PublicationError):
    """Recorded unpublished artifacts are missing or fail structural validation."""


class OperationWorkerLeaseLostError(PublicationError):
    """This process no longer owns the insertion operation's fencing token."""


class StaleSemanticSourceError(PublicationError):
    """The content generation changed while semantic artifacts were built."""


@dataclass(frozen=True)
class SemanticArtifactReference:
    artifact_id: str
    model_name: str
    model_version: str
    dimension: int
    source_generation_id: str
    artifact_path: str
    metadata_sha256: str
    artifact_sha256: str
    publication_status: str


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _manifest_digest(directory: Path) -> str:
    digest = hashlib.sha256()
    with (directory / GENERATION_MANIFEST_FILENAME).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _directory_digest(directory: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted((item for item in directory.rglob("*") if item.is_file()), key=lambda item: item.relative_to(directory).as_posix()):
        digest.update(path.relative_to(directory).as_posix().encode("utf-8"))
        digest.update(b"\0")
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        digest.update(b"\0")
    return digest.hexdigest()


def _flush_directory(path: Path) -> None:
    # Windows does not expose directory fsync through Python; artifact files
    # themselves are fsynced by the Task 4 writers and rename is same-volume.
    if os.name == "nt":
        return
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _flush_tree_directories(path: Path) -> None:
    if os.name == "nt":
        return
    directories = [item for item in path.rglob("*") if item.is_dir()]
    for directory in sorted(directories, key=lambda item: len(item.parts), reverse=True):
        _flush_directory(directory)
    _flush_directory(path)


class GenerationReadLease(AbstractContextManager):
    """Cross-process SQLite lease that pins one generation during a request."""

    def __init__(self, store: DynamicStateStore, generation_id: str | None, ttl: float) -> None:
        self.store = store
        self.generation_id = generation_id
        self.semantic_reference: SemanticArtifactReference | None = None
        self.lease_id = uuid.uuid4().hex
        self.ttl = ttl
        self._stopped = threading.Event()
        self._thread: threading.Thread | None = None

    def __enter__(self) -> "GenerationReadLease":
        connection = self.store._transaction()
        try:
            active = connection.execute(
                "SELECT generation_id FROM active_generation WHERE singleton=1"
            ).fetchone()
            if active is None:
                raise PublicationError("active generation pointer is missing")
            if self.generation_id is not None and active["generation_id"] != self.generation_id:
                raise PublicationError("generation is no longer active")
            self.generation_id = str(active["generation_id"])
            semantic = connection.execute(
                "SELECT a.artifact_id,a.model_name,a.model_version,a.dimension,"
                "a.source_generation_id,a.artifact_path,a.metadata_sha256,a.artifact_sha256,"
                "a.publication_status FROM active_semantic_reference p "
                "JOIN semantic_artifacts a ON a.artifact_id=p.artifact_id "
                "WHERE p.singleton=1"
            ).fetchone()
            pointer = connection.execute(
                "SELECT artifact_id FROM active_semantic_reference WHERE singleton=1"
            ).fetchone()
            semantic_state = connection.execute(
                "SELECT initialized FROM semantic_state WHERE singleton=1"
            ).fetchone()
            if (pointer is not None and semantic is None) or (
                pointer is None and semantic_state is not None and semantic_state["initialized"]
            ):
                raise PublicationError("initialized semantic reference is missing or corrupt")
            if semantic is not None:
                if semantic["publication_status"] != "published":
                    raise PublicationError("active semantic reference is not published")
                self.semantic_reference = SemanticArtifactReference(
                    artifact_id=semantic["artifact_id"],
                    model_name=semantic["model_name"],
                    model_version=semantic["model_version"],
                    dimension=int(semantic["dimension"]),
                    source_generation_id=semantic["source_generation_id"],
                    artifact_path=semantic["artifact_path"],
                    metadata_sha256=semantic["metadata_sha256"],
                    artifact_sha256=semantic["artifact_sha256"],
                    publication_status=semantic["publication_status"],
                )
                connection.execute(
                    "INSERT INTO semantic_reader_leases(lease_id,artifact_id,expires_at) VALUES(?,?,?)",
                    (self.lease_id, semantic["artifact_id"], time.time() + self.ttl),
                )
            connection.execute(
                "INSERT INTO generation_reader_leases(lease_id,generation_id,expires_at) VALUES(?,?,?)",
                (self.lease_id, self.generation_id, time.time() + self.ttl),
            )
            self.store._commit_close(connection)
        except BaseException:
            if connection.in_transaction:
                self.store._rollback_close(connection)
            raise
        self._thread = threading.Thread(target=self._heartbeat, daemon=True)
        self._thread.start()
        return self

    def _heartbeat(self) -> None:
        interval = max(0.1, self.ttl / 3)
        while not self._stopped.wait(interval):
            try:
                connection = self.store._transaction()
                connection.execute(
                    "UPDATE generation_reader_leases SET expires_at=? WHERE lease_id=?",
                    (time.time() + self.ttl, self.lease_id),
                )
                connection.execute(
                    "UPDATE semantic_reader_leases SET expires_at=? WHERE lease_id=?",
                    (time.time() + self.ttl, self.lease_id),
                )
                self.store._commit_close(connection)
            except Exception:
                # Expiry is conservative recovery behavior; callers keep their
                # loaded immutable snapshot and must fail if artifacts vanish.
                return

    def __exit__(self, exc_type, exc, traceback) -> None:
        self._stopped.set()
        if self._thread is not None:
            self._thread.join(timeout=max(1.0, self.ttl))
        connection = self.store._transaction()
        try:
            connection.execute(
                "DELETE FROM generation_reader_leases WHERE lease_id=?", (self.lease_id,)
            )
            connection.execute(
                "DELETE FROM semantic_reader_leases WHERE lease_id=?", (self.lease_id,)
            )
            self.store._commit_close(connection)
        except BaseException:
            if connection.in_transaction:
                self.store._rollback_close(connection)
            raise


class GenerationPublisher:
    """Validate, promote, publish, recover and retain immutable generations."""

    def __init__(self, store: DynamicStateStore, *, snapshot_cache_size: int = 4) -> None:
        if isinstance(snapshot_cache_size, bool) or not isinstance(snapshot_cache_size, int) or snapshot_cache_size < 1:
            raise ValueError("snapshot_cache_size must be a positive integer")
        self.store = store
        self.snapshot_cache_size = snapshot_cache_size
        self._snapshot_cache: OrderedDict[str, DeltaGenerationSnapshot] = OrderedDict()
        self._snapshot_cache_lock = threading.RLock()
        self._base_snapshots: dict[str, object] = {
            store.base_generation_id: store._base_snapshot
        }
        self.generations_directory = (
            store.data_root / "indexes" / "dynamic" / "generations"
        )
        self.semantic_generations_directory = (
            store.data_root / "indexes" / "dynamic" / "semantic-generations"
        )

    def _assert_worker_lease(
        self, connection: sqlite3.Connection, operation_id: str, lease_id: str | None
    ) -> None:
        try:
            self.store.assert_operation_worker_in_transaction(
                connection, operation_id, lease_id
            )
        except InvalidStateInputError as error:
            raise OperationWorkerLeaseLostError(str(error)) from error

    def active_generation_id(self) -> str:
        connection = self.store._connect()
        try:
            row = connection.execute(
                "SELECT generation_id FROM active_generation WHERE singleton=1"
            ).fetchone()
            if row is None:
                raise PublicationError("active generation pointer is missing")
            return str(row["generation_id"])
        finally:
            connection.close()

    def publish_full_generation(
        self,
        candidate_directory: str | os.PathLike[str],
        *,
        expected_active_generation_id: str,
        after_promotion: Callable[[Path], None] | None = None,
    ) -> DeltaGenerationSnapshot:
        """Validate and atomically activate a complete immutable corpus generation."""
        from .full_generation import FullCorpusPublisher

        return FullCorpusPublisher(self).publish(
            candidate_directory,
            expected_active_generation_id=expected_active_generation_id,
            after_promotion=after_promotion,
        )

    def rollback_full_generation(
        self, generation_id: str, *, expected_active_generation_id: str
    ) -> DeltaGenerationSnapshot:
        """Restore the exact generation recorded before a full-corpus switch."""
        from .full_generation import FullCorpusPublisher

        return FullCorpusPublisher(self).rollback(
            generation_id, expected_active_generation_id=expected_active_generation_id
        )

    def recover_full_generations(self) -> dict[str, tuple[str, ...]]:
        """Inspect full-generation packages after restart without implicit activation."""
        from .full_generation import FullCorpusPublisher

        return FullCorpusPublisher(self).recover()

    def capture_reader(self, *, lease_seconds: float = 120.0) -> GenerationReadLease:
        if lease_seconds <= 0:
            raise ValueError("lease_seconds must be positive")
        return GenerationReadLease(self.store, None, lease_seconds)

    @contextmanager
    def capture_snapshot(self, *, lease_seconds: float = 120.0):
        """Pin and load one complete generation for a request's full lifetime."""
        with self.capture_reader(lease_seconds=lease_seconds) as lease:
            with self._snapshot_cache_lock:
                snapshot = self._snapshot_cache.get(lease.generation_id)
                if snapshot is None:
                    snapshot = self.load_generation(lease.generation_id)
                    self._snapshot_cache[lease.generation_id] = snapshot
                    while len(self._snapshot_cache) > self.snapshot_cache_size:
                        self._snapshot_cache.popitem(last=False)
                else:
                    self._snapshot_cache.move_to_end(lease.generation_id)
            captured = copy.copy(snapshot)
            captured.semantic_reference = lease.semantic_reference
            yield captured

    def _cache_snapshot(self, snapshot: DeltaGenerationSnapshot) -> None:
        with self._snapshot_cache_lock:
            self._snapshot_cache[snapshot.generation_id] = snapshot
            self._snapshot_cache.move_to_end(snapshot.generation_id)
            while len(self._snapshot_cache) > self.snapshot_cache_size:
                self._snapshot_cache.popitem(last=False)

    @staticmethod
    def _semantic_reference_from_row(row) -> SemanticArtifactReference:
        return SemanticArtifactReference(
            artifact_id=row["artifact_id"],
            model_name=row["model_name"],
            model_version=row["model_version"],
            dimension=int(row["dimension"]),
            source_generation_id=row["source_generation_id"],
            artifact_path=row["artifact_path"],
            metadata_sha256=row["metadata_sha256"],
            artifact_sha256=row["artifact_sha256"],
            publication_status=row["publication_status"],
        )

    def active_semantic_reference(self) -> SemanticArtifactReference | None:
        connection = self.store._connect()
        try:
            row = connection.execute(
                "SELECT a.* FROM active_semantic_reference p "
                "JOIN semantic_artifacts a ON a.artifact_id=p.artifact_id "
                "WHERE p.singleton=1"
            ).fetchone()
            if row is None:
                state = connection.execute(
                    "SELECT initialized FROM semantic_state WHERE singleton=1"
                ).fetchone()
                pointer = connection.execute(
                    "SELECT artifact_id FROM active_semantic_reference WHERE singleton=1"
                ).fetchone()
                if pointer is not None or state is None or state["initialized"]:
                    raise PublicationError("initialized semantic reference is missing or corrupt")
                return None
            if row["publication_status"] != "published":
                raise PublicationError("active semantic reference is not published")
            return self._semantic_reference_from_row(row)
        finally:
            connection.close()

    def register_base_semantic_reference(
        self,
        *,
        model_name: str,
        model_version: str,
        dimension: int,
        artifact_directory: str | os.PathLike[str],
        metadata_sha256: str,
    ) -> SemanticArtifactReference:
        """Register the validated legacy semantic directory once as immutable base."""
        directory = Path(artifact_directory).resolve()
        if self.store.data_root not in directory.parents:
            raise PublicationError("base semantic artifacts must be within the data root")
        if not isinstance(model_name, str) or not model_name or not isinstance(model_version, str) or not model_version:
            raise ValueError("semantic model identity must be non-empty strings")
        if isinstance(dimension, bool) or not isinstance(dimension, int) or dimension < 1:
            raise ValueError("semantic model dimension must be positive")
        if not re.fullmatch(r"[0-9a-f]{64}", metadata_sha256):
            raise ValueError("metadata_sha256 must be a lowercase SHA-256 digest")
        artifact_digest = _directory_digest(directory)
        artifact_id = f"base-{model_version}-{artifact_digest[:16]}"
        relative = directory.relative_to(self.store.data_root).as_posix()
        connection = self.store._transaction()
        try:
            active = connection.execute(
                "SELECT artifact_id FROM active_semantic_reference WHERE singleton=1"
            ).fetchone()
            if active is not None:
                row = connection.execute(
                    "SELECT * FROM semantic_artifacts WHERE artifact_id=?", (active["artifact_id"],)
                ).fetchone()
                if row is None or row["publication_status"] != "published":
                    raise PublicationError("active semantic reference metadata is missing or invalid")
                reference = self._semantic_reference_from_row(row)
                self.store._commit_close(connection)
                return reference
            state = connection.execute(
                "SELECT initialized FROM semantic_state WHERE singleton=1"
            ).fetchone()
            if state is None or state["initialized"]:
                raise PublicationError("initialized semantic reference is missing or corrupt")
            connection.execute(
                "INSERT OR IGNORE INTO semantic_artifacts(artifact_id,model_name,model_version,dimension,"
                "source_generation_id,artifact_path,staging_path,metadata_sha256,artifact_sha256,"
                "publication_status,created_at,published_at) VALUES(?,?,?,?,?,?,NULL,?,?, 'published',?,?)",
                (artifact_id, model_name, model_version, dimension, "base", relative,
                 metadata_sha256, artifact_digest, _now(), _now()),
            )
            connection.execute(
                "INSERT INTO active_semantic_reference(singleton,artifact_id,updated_at) VALUES(1,?,?)",
                (artifact_id, _now()),
            )
            connection.execute("UPDATE semantic_state SET initialized=1 WHERE singleton=1")
            row = connection.execute(
                "SELECT * FROM semantic_artifacts WHERE artifact_id=?", (artifact_id,)
            ).fetchone()
            self.store._commit_close(connection)
            return self._semantic_reference_from_row(row)
        except BaseException:
            if connection.in_transaction:
                self.store._rollback_close(connection)
            raise

    def publish_semantic_refresh(
        self, staging_directory: str | os.PathLike[str]
    ) -> SemanticArtifactReference:
        """Validate, promote, then atomically switch the active semantic reference."""
        from ..semantic.refresh import validate_lsa_refresh

        staging = Path(staging_directory).resolve()
        if not staging.is_dir() or self.store.data_root not in staging.parents:
            raise PublicationError("semantic staging directory must exist within the data root")
        manifest, _model, _index, _coverage = validate_lsa_refresh(staging)
        source_generation_id = manifest["corpus_generation_id"]
        self._validate_semantic_source_coverage(
            source_generation_id, _coverage["source_document_ids"]
        )
        # Confirm the build source is still current before reserving a publication intent.
        connection = self.store._transaction()
        try:
            active = connection.execute(
                "SELECT generation_id FROM active_generation WHERE singleton=1"
            ).fetchone()
            if active is None or active["generation_id"] != source_generation_id:
                raise StaleSemanticSourceError(
                    "content generation advanced during semantic refresh; rebuild from the active generation"
                )
            connection.execute("COMMIT")
        except BaseException:
            if connection.in_transaction:
                self.store._rollback_close(connection)
            raise

        manifest_sha = hashlib.sha256((staging / "semantic-refresh.json").read_bytes()).hexdigest()
        metadata_sha = hashlib.sha256(
            (staging / "semantic" / "embedding_metadata.json").read_bytes()
        ).hexdigest()
        artifact_id = f"lsa-{manifest['model_version']}-{manifest_sha[:16]}"
        final = self.semantic_generations_directory / artifact_id
        if final.exists():
            raise PublicationError("semantic artifact destination already exists")
        if staging.drive.lower() != final.drive.lower():
            raise PublicationError("semantic staging and final artifacts must be on the same volume")
        relative = final.relative_to(self.store.data_root).as_posix()
        connection = self.store._transaction()
        try:
            active = connection.execute(
                "SELECT generation_id FROM active_generation WHERE singleton=1"
            ).fetchone()
            if active is None or active["generation_id"] != source_generation_id:
                raise StaleSemanticSourceError("content generation advanced before semantic promotion")
            connection.execute(
                "INSERT INTO semantic_artifacts(artifact_id,model_name,model_version,dimension,"
                "source_generation_id,artifact_path,staging_path,metadata_sha256,artifact_sha256,"
                "publication_status,created_at) VALUES(?,?,?,?,?,?,?,?,?,'staging',?)",
                (artifact_id, manifest["model_name"], manifest["model_version"], manifest["dimension"],
                 source_generation_id, relative, str(staging), metadata_sha, _directory_digest(staging), _now()),
            )
            self.store._commit_close(connection)
        except BaseException:
            if connection.in_transaction:
                self.store._rollback_close(connection)
            raise

        self.semantic_generations_directory.mkdir(parents=True, exist_ok=True)
        try:
            _flush_tree_directories(staging)
            os.replace(staging, final)
            _flush_directory(final.parent)
            connection = self.store._transaction()
            try:
                connection.execute(
                    "UPDATE semantic_artifacts SET publication_status='promoted' "
                    "WHERE artifact_id=? AND publication_status='staging'",
                    (artifact_id,),
                )
                self.store._commit_close(connection)
            except BaseException:
                if connection.in_transaction:
                    self.store._rollback_close(connection)
                raise
        except OSError as error:
            raise PublicationError(f"semantic artifact promotion failed: {error}") from error
        self._finish_semantic_publication(artifact_id, final)
        return self.active_semantic_reference()

    def _finish_semantic_publication(self, artifact_id: str, final_directory: Path) -> None:
        from ..semantic.refresh import validate_lsa_refresh

        manifest, _model, _index, coverage = validate_lsa_refresh(final_directory)
        artifact_sha = _directory_digest(final_directory)
        metadata_sha = hashlib.sha256(
            (final_directory / "semantic" / "embedding_metadata.json").read_bytes()
        ).hexdigest()
        if manifest["corpus_generation_id"] != coverage["corpus_generation_id"]:
            raise PublicationError("semantic coverage source differs from the refresh manifest")
        self._validate_semantic_source_coverage(
            manifest["corpus_generation_id"], coverage["source_document_ids"]
        )
        connection = self.store._transaction()
        try:
            row = connection.execute(
                "SELECT * FROM semantic_artifacts WHERE artifact_id=?", (artifact_id,)
            ).fetchone()
            active_content = connection.execute(
                "SELECT generation_id FROM active_generation WHERE singleton=1"
            ).fetchone()
            if row is None or row["publication_status"] not in ("staging", "promoted"):
                raise PublicationError("semantic artifact is not eligible for publication")
            if (
                row["artifact_sha256"] != artifact_sha
                or row["metadata_sha256"] != metadata_sha
                or row["source_generation_id"] != manifest["corpus_generation_id"]
                or row["model_name"] != manifest["model_name"]
                or row["model_version"] != manifest["model_version"]
                or row["dimension"] != manifest["dimension"]
            ):
                raise PublicationError("semantic artifact metadata differs from its SQLite intent")
            if active_content is None or active_content["generation_id"] != row["source_generation_id"]:
                raise StaleSemanticSourceError(
                    "content generation advanced during semantic promotion; rebuild from the active generation"
                )
            old = connection.execute(
                "SELECT artifact_id FROM active_semantic_reference WHERE singleton=1"
            ).fetchone()
            if old is not None and old["artifact_id"] != artifact_id:
                connection.execute(
                    "UPDATE semantic_artifacts SET publication_status='retired',retired_at=? "
                    "WHERE artifact_id=? AND publication_status='published'",
                    (_now(), old["artifact_id"]),
                )
            connection.execute(
                "UPDATE semantic_artifacts SET publication_status='published',staging_path=NULL,published_at=? "
                "WHERE artifact_id=?",
                (_now(), artifact_id),
            )
            connection.execute(
                "INSERT INTO active_semantic_reference(singleton,artifact_id,updated_at) VALUES(1,?,?) "
                "ON CONFLICT(singleton) DO UPDATE SET artifact_id=excluded.artifact_id,updated_at=excluded.updated_at",
                (artifact_id, _now()),
            )
            connection.execute("UPDATE semantic_state SET initialized=1 WHERE singleton=1")
            self.store._commit_close(connection)
        except BaseException:
            if connection.in_transaction:
                self.store._rollback_close(connection)
            raise

    def resume_semantic_publication(self, artifact_id: str) -> SemanticArtifactReference:
        connection = self.store._connect()
        try:
            row = connection.execute(
                "SELECT publication_status,artifact_path,staging_path FROM semantic_artifacts WHERE artifact_id=?",
                (artifact_id,),
            ).fetchone()
        finally:
            connection.close()
        if row is None or row["publication_status"] not in ("staging", "promoted"):
            raise PublicationError("semantic artifact is not recoverable")
        final = (self.store.data_root / row["artifact_path"]).resolve()
        if self.store.data_root not in final.parents:
            raise PublicationError("semantic artifact path escapes data root")
        try:
            final.stat()
            final_exists = True
        except FileNotFoundError:
            final_exists = False
        if final_exists and not final.is_dir():
            raise UnrecoverableGenerationArtifactsError(
                "recorded promoted artifact path is not a directory"
            )
        if not final_exists:
            source = Path(row["staging_path"]) if row["staging_path"] else None
            if source is None or not source.is_dir():
                raise PublicationError("semantic staging and promoted artifacts are missing")
            from ..semantic.refresh import validate_lsa_refresh

            validate_lsa_refresh(source)
            final.parent.mkdir(parents=True, exist_ok=True)
            os.replace(source, final)
        self._finish_semantic_publication(artifact_id, final)
        return self.active_semantic_reference()

    def recover_semantic_artifacts(self) -> dict[str, tuple[str, ...]]:
        from ..semantic.refresh import validate_lsa_refresh

        connection = self.store._connect()
        try:
            rows = connection.execute(
                "SELECT artifact_id,artifact_path,staging_path,artifact_sha256,metadata_sha256 "
                "FROM semantic_artifacts WHERE publication_status IN ('staging','promoted')"
            ).fetchall()
        finally:
            connection.close()
        valid, invalid, missing, retire = [], [], [], []
        for row in rows:
            final = self.store.data_root / row["artifact_path"]
            directory = final if final.is_dir() else Path(row["staging_path"] or "")
            if not directory.is_dir():
                missing.append(row["artifact_id"])
                retire.append(row["artifact_id"])
                continue
            try:
                manifest, _model, _index, _coverage = validate_lsa_refresh(directory)
                artifact_sha = _directory_digest(directory)
                metadata_sha = hashlib.sha256((directory / "semantic" / "embedding_metadata.json").read_bytes()).hexdigest()
                if artifact_sha != row["artifact_sha256"] or metadata_sha != row["metadata_sha256"]:
                    raise PublicationError("semantic checksums differ from SQLite intent")
                if manifest["corpus_generation_id"] != self.active_generation_id():
                    # Valid but stale artifacts remain unpublished and can be discarded.
                    invalid.append(row["artifact_id"])
                    retire.append(row["artifact_id"])
                else:
                    valid.append(row["artifact_id"])
            except Exception:
                invalid.append(row["artifact_id"])
                retire.append(row["artifact_id"])
        if retire:
            connection = self.store._transaction()
            try:
                connection.executemany(
                    "UPDATE semantic_artifacts SET publication_status='retired',retired_at=? "
                    "WHERE artifact_id=? AND publication_status IN ('staging','promoted')",
                    ((_now(), artifact_id) for artifact_id in retire),
                )
                self.store._commit_close(connection)
            except BaseException:
                if connection.in_transaction:
                    self.store._rollback_close(connection)
                raise
        return {"validated_unpublished": tuple(valid), "invalid": tuple(invalid), "missing": tuple(missing)}

    def validate_active_semantic_reference(self) -> SemanticArtifactReference:
        reference = self.active_semantic_reference()
        if reference is None:
            raise PublicationError("active semantic reference is not initialized")
        directory = (self.store.data_root / reference.artifact_path).resolve()
        if self.store.data_root not in directory.parents or not directory.is_dir():
            raise PublicationError("active semantic artifact directory is missing or unsafe")
        if _directory_digest(directory) != reference.artifact_sha256:
            raise PublicationError("active semantic artifacts differ from their published checksum")
        nested = directory / "semantic"
        metadata_directory = nested if nested.is_dir() else directory
        metadata_path = metadata_directory / "embedding_metadata.json"
        if hashlib.sha256(metadata_path.read_bytes()).hexdigest() != reference.metadata_sha256:
            raise PublicationError("active semantic metadata differs from its published checksum")
        return reference

    def _validate_semantic_source_coverage(self, source_generation_id: str, declared_ids) -> None:
        snapshot = self.load_generation(source_generation_id)
        actual_ids = snapshot.document_store.doc_ids()
        if list(declared_ids) != actual_ids:
            raise PublicationError(
                "semantic coverage does not match every document in its source generation"
            )

    def cleanup_semantic_artifacts(self, *, retain_seconds: float = 3600.0) -> tuple[str, ...]:
        if retain_seconds < 0:
            raise ValueError("retain_seconds must be non-negative")
        now = time.time()
        connection = self.store._transaction()
        try:
            connection.execute("DELETE FROM semantic_reader_leases WHERE expires_at<=?", (now,))
            active = connection.execute(
                "SELECT artifact_id FROM active_semantic_reference WHERE singleton=1"
            ).fetchone()
            active_id = None if active is None else active["artifact_id"]
            rows = connection.execute(
                "SELECT artifact_id,artifact_path,staging_path,retired_at,source_generation_id FROM semantic_artifacts "
                "WHERE publication_status='retired'"
            ).fetchall()
            candidates = []
            for row in rows:
                if row["artifact_id"] == active_id or Path(row["artifact_path"]).as_posix() == "indexes/semantic":
                    continue
                if not row["retired_at"] or now - datetime.fromisoformat(row["retired_at"]).timestamp() < retain_seconds:
                    continue
                lease = connection.execute(
                    "SELECT 1 FROM semantic_reader_leases WHERE artifact_id=? LIMIT 1",
                    (row["artifact_id"],),
                ).fetchone()
                if lease is None:
                    candidates.append((row["artifact_id"], row["artifact_path"], row["staging_path"]))
            # Remove files before rows while holding the write lock. A crash can
            # then leave retryable retired rows, never untracked artifact trees.
            for artifact_id, relative, staging_path in candidates:
                for raw_path in (relative, staging_path):
                    if not raw_path:
                        continue
                    directory = (self.store.data_root / raw_path).resolve() if not Path(raw_path).is_absolute() else Path(raw_path).resolve()
                    if self.store.data_root not in directory.parents:
                        raise PublicationError("semantic artifact path escapes data root")
                    if directory.exists():
                        shutil.rmtree(directory, ignore_errors=False)
                connection.execute("DELETE FROM semantic_artifacts WHERE artifact_id=?", (artifact_id,))
            self.store._commit_close(connection)
        except BaseException:
            if connection.in_transaction:
                self.store._rollback_close(connection)
            raise
        removed = []
        for artifact_id, _relative, _staging_path in candidates:
            removed.append(artifact_id)
        return tuple(removed)

    def publish(
        self,
        staged: DeltaGenerationSnapshot,
        *,
        operation_id: str,
        expected_parent_generation_id: str,
        response_metadata: dict | None = None,
        worker_lease_id: str | None = None,
    ) -> DeltaGenerationSnapshot:
        """Promote validated artifacts and atomically commit visibility/state."""
        if not isinstance(staged, DeltaGenerationSnapshot) or staged.generation_directory is None:
            raise TypeError("staged must be a loaded DeltaGenerationSnapshot")
        if staged.parent_generation is None or staged.parent_generation.generation_id != expected_parent_generation_id:
            raise PublicationError("staged generation parent does not match expected parent")
        source = staged.generation_directory.resolve()
        if not source.is_dir():
            raise PublicationError("staged generation directory is missing")
        # Re-read to verify its manifest and all artifact checksums before the
        # directory receives a permanent name.
        DeltaGenerationSnapshot.load(
            staged.base_root, source, generation_id=staged.generation_id,
            parent_generation=staged.parent_generation,
        )
        _flush_tree_directories(source)
        expected_doc = self.store.get_operation(operation_id)
        if expected_doc.state != "pending" or expected_doc.document_id is None:
            raise PublicationError("operation is not pending with a reserved document ID")
        if expected_doc.document_id not in {row["doc_id"] for row in staged.delta_documents}:
            raise PublicationError("staged generation does not contain the operation document")

        final = self.generations_directory / staged.generation_id
        if source.drive.lower() != final.drive.lower():
            raise PublicationError("staging and final generation must be on the same volume")
        self.generations_directory.mkdir(parents=True, exist_ok=True)
        if final.exists():
            raise PublicationError("immutable generation destination already exists")
        digest = _manifest_digest(source)
        connection = self.store._transaction()
        try:
            active = connection.execute(
                "SELECT generation_id FROM active_generation WHERE singleton=1"
            ).fetchone()
            if active is None or active["generation_id"] != expected_parent_generation_id:
                raise StaleParentGenerationError("active generation changed before staging")
            operation = connection.execute(
                "SELECT state FROM operations WHERE operation_id=?", (operation_id,)
            ).fetchone()
            if operation is None or operation["state"] != "pending":
                raise PublicationError("operation is no longer eligible for publication")
            self._assert_worker_lease(connection, operation_id, worker_lease_id)
            connection.execute(
                "INSERT INTO generations(generation_id,parent_generation_id,status,artifact_path,staging_path,manifest_sha256,operation_id,created_at) "
                "VALUES(?,?,'staging',?,?,?,?,?)",
                (staged.generation_id, expected_parent_generation_id,
                 str(final.relative_to(self.store.data_root)), str(source), digest, operation_id, _now()),
            )
            self.store._commit_close(connection)
        except BaseException:
            if connection.in_transaction:
                self.store._rollback_close(connection)
            raise

        # Keep the writer transaction across the short same-volume rename so
        # another process cannot take over an expired lease mid-promotion.
        # A process exit rolls back the status update while leaving the final
        # directory discoverable from the recorded intent.
        connection = self.store._transaction()
        try:
            self._assert_worker_lease(connection, operation_id, worker_lease_id)
            os.replace(source, final)
            _flush_directory(final.parent)
            cursor = connection.execute(
                "UPDATE generations SET status='promoted',staging_path=NULL WHERE generation_id=? AND status='staging'",
                (staged.generation_id,),
            )
            if cursor.rowcount != 1:
                raise PublicationError("generation intent changed during promotion")
            self.store._commit_close(connection)
        except OSError as error:
            if connection.in_transaction:
                self.store._rollback_close(connection)
            raise PublicationError(f"generation promotion failed: {error}") from error
        except BaseException:
            if connection.in_transaction:
                self.store._rollback_close(connection)
            raise
        final_snapshot = DeltaGenerationSnapshot.load(
            staged.base_root, final, generation_id=staged.generation_id,
            parent_generation=staged.parent_generation,
        )
        connection = self.store._transaction()
        try:
            active = connection.execute(
                "SELECT generation_id FROM active_generation WHERE singleton=1"
            ).fetchone()
            if active is None or active["generation_id"] != expected_parent_generation_id:
                raise StaleParentGenerationError("active generation advanced; staged generation remains unpublished")
            self._assert_worker_lease(connection, operation_id, worker_lease_id)
            row = connection.execute(
                "SELECT status,operation_id,manifest_sha256 FROM generations WHERE generation_id=?",
                (staged.generation_id,),
            ).fetchone()
            if row is None or row["status"] != "promoted" or row["operation_id"] != operation_id or row["manifest_sha256"] != _manifest_digest(final):
                raise PublicationError("generation metadata does not match promoted artifacts")
            connection.execute(
                "UPDATE generations SET status='published',published_at=? WHERE generation_id=?",
                (_now(), staged.generation_id),
            )
            connection.execute(
                "UPDATE active_generation SET generation_id=?,updated_at=? WHERE singleton=1",
                (staged.generation_id, _now()),
            )
            self.store.mark_operation_published_in_transaction(
                connection, operation_id,
                {"operation_id": operation_id, "doc_id": expected_doc.document_id,
                 "status": "indexed", "generation": staged.generation_id,
                 **(response_metadata or {})},
            )
            connection.execute(
                "UPDATE generations SET status='retired',retired_at=? "
                "WHERE generation_id=? AND status='published'",
                (_now(), expected_parent_generation_id),
            )
            self.store._commit_close(connection)
        except BaseException:
            if connection.in_transaction:
                self.store._rollback_close(connection)
            raise
        self._cache_snapshot(final_snapshot)
        return final_snapshot

    def unpublished_operation_generation(self, operation_id: str) -> tuple[str, str, str] | None:
        """Return an operation's recoverable generation, if one was staged."""
        connection = self.store._connect()
        try:
            row = connection.execute(
                "SELECT generation_id,parent_generation_id,status FROM generations "
                "WHERE operation_id=?",
                (operation_id,),
            ).fetchone()
            if row is None or row["status"] not in ("staging", "promoted"):
                return None
            return row["generation_id"], row["parent_generation_id"], row["status"]
        finally:
            connection.close()

    def fail_unrecoverable_unpublished(
        self,
        generation_id: str,
        *,
        operation_id: str,
        expected_parent_generation_id: str,
        worker_lease_id: str,
        reason: str,
    ) -> str:
        """Atomically retire invalid intent and fail its pending operation.

        Returns ``failed``, ``already_published``, ``already_failed``,
        ``stale_parent``, or ``lease_lost``. A failed generation is never made
        active, and its document/term reservations remain permanently burned.
        """
        if not all(isinstance(value, str) and value for value in (
            generation_id, operation_id, expected_parent_generation_id,
            worker_lease_id, reason,
        )):
            raise ValueError("recovery identities, lease, and reason must be non-empty strings")
        connection = self.store._transaction()
        try:
            operation = connection.execute(
                "SELECT state,doc_id FROM operations WHERE operation_id=?",
                (operation_id,),
            ).fetchone()
            generation = connection.execute(
                "SELECT parent_generation_id,status,operation_id FROM generations "
                "WHERE generation_id=?",
                (generation_id,),
            ).fetchone()
            active = connection.execute(
                "SELECT generation_id FROM active_generation WHERE singleton=1"
            ).fetchone()
            if operation is None or generation is None or active is None:
                raise PublicationError("recovery operation or generation metadata is missing")
            if operation["state"] == "published" or (
                generation["status"] == "published"
                or active["generation_id"] == generation_id
            ):
                self.store._commit_close(connection)
                return "already_published"
            if operation["state"] == "failed":
                self.store._commit_close(connection)
                return "already_failed"
            if generation["status"] == "retired":
                if (
                    operation["state"] == "pending"
                    and active["generation_id"] != generation["parent_generation_id"]
                ):
                    self.store._commit_close(connection)
                    return "stale_parent"
                raise PublicationError(
                    "retired generation is not a failed or stale operation"
                )
            if (
                operation["state"] != "pending"
                or generation["operation_id"] != operation_id
                or generation["status"] not in ("staging", "promoted")
                or generation["parent_generation_id"] != expected_parent_generation_id
            ):
                raise PublicationError("recovery operation does not own this unpublished generation")
            if active["generation_id"] != expected_parent_generation_id:
                self.store._commit_close(connection)
                return "stale_parent"
            lease = connection.execute(
                "SELECT lease_id,expires_at FROM operation_workers WHERE operation_id=?",
                (operation_id,),
            ).fetchone()
            if (
                lease is None or lease["lease_id"] != worker_lease_id
                or float(lease["expires_at"]) <= time.time()
            ):
                self.store._commit_close(connection)
                return "lease_lost"

            now = _now()
            cursor = connection.execute(
                "UPDATE generations SET status='retired',operation_id=NULL,retired_at=? "
                "WHERE generation_id=? AND operation_id=? AND status IN ('staging','promoted')",
                (now, generation_id, operation_id),
            )
            if cursor.rowcount != 1:
                raise PublicationError("unpublished generation changed during recovery")
            doc_id = int(operation["doc_id"])
            self.store.fail_operation_in_transaction(
                connection,
                operation_id,
                {
                    "operation_id": operation_id,
                    "doc_id": doc_id,
                    "status": "failed",
                    "error": {
                        "code": "index_commit_failed",
                        "message": "staged generation artifacts could not be recovered",
                    },
                    "recovery_reason": reason[:500],
                },
            )
            self.store._commit_close(connection)
            return "failed"
        except BaseException:
            if connection.in_transaction:
                self.store._rollback_close(connection)
            raise

    def abandon_stale_unpublished(
        self, generation_id: str, *, worker_lease_id: str | None = None
    ) -> None:
        """Detach an unpublished child of an obsolete parent for safe rebase."""
        connection = self.store._transaction()
        try:
            row = connection.execute(
                "SELECT parent_generation_id,status,operation_id FROM generations WHERE generation_id=?",
                (generation_id,),
            ).fetchone()
            active = connection.execute(
                "SELECT generation_id FROM active_generation WHERE singleton=1"
            ).fetchone()
            if row is None or row["status"] not in ("staging", "promoted"):
                raise PublicationError("generation is not an unpublished generation")
            if active is None or active["generation_id"] == row["parent_generation_id"]:
                raise PublicationError("cannot abandon a generation whose parent is still active")
            if row["operation_id"] is not None:
                self._assert_worker_lease(connection, row["operation_id"], worker_lease_id)
            connection.execute(
                "UPDATE generations SET status='retired',operation_id=NULL,retired_at=? "
                "WHERE generation_id=?",
                (_now(), generation_id),
            )
            self.store._commit_close(connection)
        except BaseException:
            if connection.in_transaction:
                self.store._rollback_close(connection)
            raise

    def resume_unpublished(
        self,
        generation_id: str,
        *,
        parent_generation: DeltaGenerationSnapshot,
        response_metadata: dict | None = None,
        worker_lease_id: str | None = None,
    ) -> DeltaGenerationSnapshot:
        """Finish publication of a DB-recorded generation after a crash.

        The operation ID and permanent document reservation come from SQLite;
        this method never claims an operation or allocates an ID.
        """
        connection = self.store._connect()
        try:
            row = connection.execute(
                "SELECT parent_generation_id,status,artifact_path,staging_path,manifest_sha256,operation_id "
                "FROM generations WHERE generation_id=?", (generation_id,)
            ).fetchone()
            active = connection.execute(
                "SELECT generation_id FROM active_generation WHERE singleton=1"
            ).fetchone()
        finally:
            connection.close()
        if row is None or row["status"] not in ("staging", "promoted"):
            raise PublicationError("generation is not a recoverable unpublished generation")
        if row["parent_generation_id"] != parent_generation.generation_id:
            raise PublicationError("recovery parent does not match generation metadata")
        if active is None or active["generation_id"] != parent_generation.generation_id:
            raise StaleParentGenerationError("active generation advanced; cannot resume stale generation")
        operation_id = row["operation_id"]
        if not operation_id:
            raise PublicationError("unpublished generation has no associated operation")
        operation = self.store.get_operation(operation_id)
        if operation.state != "pending" or operation.document_id is None:
            raise PublicationError("associated operation is not pending")
        if row["artifact_path"] is None:
            raise UnrecoverableGenerationArtifactsError(
                "generation recovery intent has no artifact path"
            )
        final = (self.store.data_root / row["artifact_path"]).resolve()
        if self.store.data_root not in final.parents:
            raise UnrecoverableGenerationArtifactsError(
                "generation artifact path escapes data root"
            )
        if not final.is_dir():
            source = Path(row["staging_path"]) if row["staging_path"] else None
            if source is None:
                raise UnrecoverableGenerationArtifactsError(
                    "neither promoted artifacts nor staging directory exists"
                )
            try:
                source.stat()
            except FileNotFoundError as error:
                raise UnrecoverableGenerationArtifactsError(
                    "neither promoted artifacts nor staging directory exists"
                ) from error
            if not source.is_dir():
                raise UnrecoverableGenerationArtifactsError(
                    "recorded staging path is not a directory"
                )
            try:
                DeltaGenerationSnapshot.load(
                    parent_generation.base_root, source, generation_id=generation_id,
                    parent_generation=parent_generation,
                )
            except FileNotFoundError as error:
                raise UnrecoverableGenerationArtifactsError(
                    f"staged generation failed validation: {error}"
                ) from error
            except OSError:
                raise
            except Exception as error:
                raise UnrecoverableGenerationArtifactsError(
                    f"staged generation failed validation: {error}"
                ) from error
            final.parent.mkdir(parents=True, exist_ok=True)
            connection = self.store._transaction()
            try:
                self._assert_worker_lease(connection, operation_id, worker_lease_id)
                os.replace(source, final)
                _flush_directory(final.parent)
                cursor = connection.execute(
                    "UPDATE generations SET status='promoted',staging_path=NULL "
                    "WHERE generation_id=? AND status='staging'",
                    (generation_id,),
                )
                if cursor.rowcount != 1:
                    raise PublicationError("generation intent changed during recovery promotion")
                self.store._commit_close(connection)
            except OSError as error:
                if connection.in_transaction:
                    self.store._rollback_close(connection)
                raise PublicationError(f"recovered generation promotion failed: {error}") from error
            except BaseException:
                if connection.in_transaction:
                    self.store._rollback_close(connection)
                raise
        try:
            if _manifest_digest(final) != row["manifest_sha256"]:
                raise ValueError("recovered generation manifest checksum mismatch")
            snapshot = DeltaGenerationSnapshot.load(
                parent_generation.base_root, final, generation_id=generation_id,
                parent_generation=parent_generation,
            )
        except FileNotFoundError as error:
            raise UnrecoverableGenerationArtifactsError(
                f"promoted generation failed validation: {error}"
            ) from error
        except OSError:
            raise
        except Exception as error:
            raise UnrecoverableGenerationArtifactsError(
                f"promoted generation failed validation: {error}"
            ) from error
        if operation.document_id not in {record["doc_id"] for record in snapshot.delta_documents}:
            raise PublicationError("recovered generation omits its operation document")
        connection = self.store._transaction()
        try:
            active_now = connection.execute(
                "SELECT generation_id FROM active_generation WHERE singleton=1"
            ).fetchone()
            generation = connection.execute(
                "SELECT status,operation_id FROM generations WHERE generation_id=?",
                (generation_id,),
            ).fetchone()
            if active_now is None or active_now["generation_id"] != parent_generation.generation_id:
                raise StaleParentGenerationError("active generation advanced during recovery")
            self._assert_worker_lease(connection, operation_id, worker_lease_id)
            if generation is None or generation["operation_id"] != operation_id or generation["status"] not in ("staging", "promoted"):
                raise PublicationError("generation state changed during recovery")
            connection.execute(
                "UPDATE generations SET status='published',staging_path=NULL,published_at=? WHERE generation_id=?",
                (_now(), generation_id),
            )
            connection.execute(
                "UPDATE active_generation SET generation_id=?,updated_at=? WHERE singleton=1",
                (generation_id, _now()),
            )
            self.store.mark_operation_published_in_transaction(
                connection, operation_id,
                {"operation_id": operation_id, "doc_id": operation.document_id,
                 "status": "indexed", "generation": generation_id,
                 **(response_metadata or {})},
            )
            connection.execute(
                "UPDATE generations SET status='retired',retired_at=? "
                "WHERE generation_id=? AND status='published'",
                (_now(), parent_generation.generation_id),
            )
            self.store._commit_close(connection)
        except BaseException:
            if connection.in_transaction:
                self.store._rollback_close(connection)
            raise
        self._cache_snapshot(snapshot)
        return snapshot

    def load_active(self) -> DeltaGenerationSnapshot:
        """Load the complete explicitly linked chain named by SQLite."""
        return self.load_generation(self.active_generation_id())

    def load_generation(self, generation_id: str) -> DeltaGenerationSnapshot:
        """Load one captured generation, even after the active pointer advances."""
        connection = self.store._connect()
        try:
            chain = []
            current = generation_id
            seen = set()
            base_generation_id = None
            base_relative = "."
            while True:
                if current in seen:
                    raise PublicationError("generation parent cycle detected")
                seen.add(current)
                row = connection.execute(
                    "SELECT parent_generation_id,status,artifact_path,manifest_sha256 FROM generations WHERE generation_id=?",
                    (current,),
                ).fetchone()
                # Databases created before full-corpus publication may not
                # have a row for their legacy base generation.
                if row is None and current == "base":
                    base_generation_id = "base"
                    break
                if row is None or row["status"] not in ("published", "retired"):
                    if row is None or row["status"] != "base":
                        raise PublicationError(f"active generation metadata missing or invalid: {current}")
                if row["status"] == "base" or row["parent_generation_id"] is None:
                    base_generation_id = current
                    base_relative = row["artifact_path"] or "."
                    break
                chain.append((current, row["parent_generation_id"], row["artifact_path"], row["manifest_sha256"]))
                current = row["parent_generation_id"]
        finally:
            connection.close()
        if base_generation_id is None:
            raise PublicationError("generation chain has no base generation")
        base_root = (
            self.store.data_root
            if base_relative == "."
            else (self.store.data_root / base_relative).resolve()
        )
        if base_root != self.store.data_root and self.store.data_root not in base_root.parents:
            raise PublicationError("base generation path escapes data root")
        if not base_root.is_dir():
            raise PublicationError("base generation directory is missing")
        base_snapshot = self._base_snapshots.get(base_generation_id)
        if base_snapshot is None:
            from ..dynamic_state import _load_base_snapshot

            base_snapshot = _load_base_snapshot(
                base_root, identity_root=self.store.data_root
            )
            self._base_snapshots[base_generation_id] = base_snapshot
        snapshot = DeltaGenerationSnapshot.from_base(
            base_root,
            generation_id=base_generation_id,
            base_snapshot=base_snapshot,
        )
        for generation_id, parent_id, relative, digest in reversed(chain):
            if snapshot.generation_id != parent_id:
                raise PublicationError("generation metadata parent chain is inconsistent")
            directory = (self.store.data_root / relative).resolve()
            if self.store.data_root not in directory.parents:
                raise PublicationError("generation artifact path escapes data root")
            if _manifest_digest(directory) != digest:
                raise PublicationError("generation manifest checksum does not match SQLite metadata")
            snapshot = DeltaGenerationSnapshot.load(
                snapshot.base_root, directory, generation_id=generation_id,
                parent_generation=snapshot,
            )
        return snapshot

    def recover(self, parent_loader: Callable[[str], DeltaGenerationSnapshot]) -> dict[str, tuple[str, ...]]:
        """Classify DB-known unpublished generations; never makes them visible."""
        connection = self.store._connect()
        try:
            rows = connection.execute(
                "SELECT generation_id,parent_generation_id,status,artifact_path,staging_path,operation_id,manifest_sha256 "
                "FROM generations WHERE status IN ('staging','promoted')"
            ).fetchall()
        finally:
            connection.close()
        validated, invalid, absent = [], [], []
        for row in rows:
            directory = self.store.data_root / row["artifact_path"]
            if not directory.is_dir() and row["staging_path"]:
                directory = Path(row["staging_path"])
            if not directory.is_dir():
                fallback = self.generations_directory / row["generation_id"]
                if fallback.is_dir():
                    directory = fallback
            if not directory.is_dir():
                absent.append(row["generation_id"])
                continue
            try:
                parent = parent_loader(row["parent_generation_id"])
                if _manifest_digest(directory) != row["manifest_sha256"]:
                    raise PublicationError("manifest checksum mismatch")
                DeltaGenerationSnapshot.load(
                    parent.base_root, directory,
                    generation_id=row["generation_id"], parent_generation=parent,
                )
                validated.append(row["generation_id"])
            except Exception:
                invalid.append(row["generation_id"])
        return {"validated_unpublished": tuple(validated), "invalid": tuple(invalid), "missing": tuple(absent)}

    def cleanup_retired(self, *, retain_seconds: float = 3600.0) -> tuple[str, ...]:
        """Delete expired retired generations with no live cross-process lease."""
        cutoff = time.time()
        connection = self.store._transaction()
        try:
            connection.execute("DELETE FROM generation_reader_leases WHERE expires_at<=?", (cutoff,))
            active = connection.execute("SELECT generation_id FROM active_generation WHERE singleton=1").fetchone()[0]
            history_exists = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='corpus_generation_history'"
            ).fetchone() is not None
            rollback_protected = set()
            if history_exists:
                rollback_protected = {
                    row[0] for row in connection.execute(
                        "SELECT previous_generation_id FROM corpus_generation_history "
                        "WHERE rolled_back_at IS NULL"
                    )
                }
            rows = connection.execute(
                "SELECT generation_id,artifact_path,staging_path,published_at,retired_at "
                "FROM generations WHERE status='retired'"
            ).fetchall()
            candidates = []
            for row in rows:
                if row["generation_id"] == active or row["generation_id"] in rollback_protected:
                    continue
                child = connection.execute(
                    "SELECT 1 FROM generations WHERE parent_generation_id=? LIMIT 1",
                    (row["generation_id"],),
                ).fetchone()
                if child is not None:
                    continue
                retired_at = row["retired_at"] or row["published_at"]
                if not retired_at:
                    continue
                retired = datetime.fromisoformat(retired_at).timestamp()
                if cutoff - retired < retain_seconds:
                    continue
                lease = connection.execute(
                    "SELECT 1 FROM generation_reader_leases WHERE generation_id=? LIMIT 1",
                    (row["generation_id"],),
                ).fetchone()
                if lease is None:
                    candidates.append((row["generation_id"], row["artifact_path"], row["staging_path"]))
            # No reader can acquire a retired generation through the active
            # pointer after this transaction serializes with pointer changes.
            # Remove files before their metadata so interrupted cleanup retries.
            for generation_id, relative, staging_path in candidates:
                for raw_path in (relative, staging_path):
                    if not raw_path:
                        continue
                    directory = (self.store.data_root / raw_path).resolve() if not Path(raw_path).is_absolute() else Path(raw_path).resolve()
                    if self.store.data_root not in directory.parents:
                        raise PublicationError("generation artifact path escapes data root")
                    if directory.exists():
                        shutil.rmtree(directory, ignore_errors=False)
                connection.execute("DELETE FROM generations WHERE generation_id=?", (generation_id,))
            self.store._commit_close(connection)
        except BaseException:
            if connection.in_transaction:
                self.store._rollback_close(connection)
            raise
        removed = []
        for generation_id, _relative, _staging_path in candidates:
            removed.append(generation_id)
        return tuple(removed)
