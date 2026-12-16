"""Durable allocation and insertion-operation state for Phase 8.

This module owns SQLite reservations and operation/idempotency metadata only.
It does not publish index artifacts or expose reserved terms to search.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
import time
import uuid
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from backend.config import configured_data_root

from .indexing.lexicon import Lexicon
from .preprocessing.normalizer import normalize_text
from .preprocessing.submission import PreparedSubmission
from .preprocessing.tokenizer import tokenize

STATE_RELATIVE_PATH = Path("state") / "dynamic-content.sqlite3"
INITIALIZED_MARKER = ".dynamic-content.initialized"
PUBLIC_CALLER_SCOPE = "public"
SCHEMA_VERSION = 1
CONTENT_FINGERPRINT_VERSION = 1
REQUEST_FINGERPRINT_VERSION = 1
DEFAULT_BUSY_TIMEOUT_MS = 5000


class DynamicStateError(RuntimeError):
    """Base error for allocator and operation-state failures."""


class StateDatabaseMissingError(DynamicStateError):
    """An initialized allocator database is missing."""


class StateDatabaseCorruptError(DynamicStateError):
    """SQLite file is corrupt, incomplete, or has an unsupported schema."""


class BaseIdentityMismatchError(DynamicStateError):
    """The allocator database belongs to another root or base generation."""


class IdempotencyConflictError(DynamicStateError):
    """A caller reused an idempotency key for another canonical request."""


class OperationNotFoundError(DynamicStateError):
    """No durable operation exists for the requested operation ID."""


class InvalidStateInputError(ValueError):
    """Invalid allocator API input."""


@dataclass(frozen=True)
class OperationWorkerLease:
    """Fencing token for one process's current insertion work lease."""

    operation_id: str
    lease_id: str


@dataclass(frozen=True)
class OperationClaim:
    operation_id: str
    document_id: int | None
    state: str
    request_fingerprint: str
    content_fingerprint: str
    created: bool
    replayed: bool = False
    duplicate: bool = False
    duplicate_of: int | None = None
    response: dict[str, Any] | None = None


@dataclass(frozen=True)
class _BaseSnapshot:
    root_identity: str
    corpus_sha256: str
    lexicon_sha256: str
    base_identity: str
    document_count: int
    maximum_document_id: int
    document_offsets: dict[int, int]
    document_metadata: dict[int, dict[str, int]]
    lexicon: Lexicon
    base_fingerprints: list[tuple[int, str]]


def resolve_data_root(data_root: str | os.PathLike[str] | None = None) -> Path:
    """Resolve the configured root using the existing ``CODEATLAS_ROOT`` convention."""
    if data_root is not None:
        value = Path(data_root).expanduser()
    else:
        value = configured_data_root()
    return value.resolve()


def _active_base_generation(data_root: Path, database_path: Path) -> tuple[str, Path]:
    """Resolve the base directory through the SQLite active content pointer."""
    if not database_path.is_file():
        return "base", data_root
    try:
        connection = sqlite3.connect(database_path.as_uri() + "?mode=ro", uri=True)
        try:
            tables = {
                row[0] for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            if not {"active_generation", "generations"} <= tables:
                return "base", data_root
            row = connection.execute(
                "SELECT generation_id FROM active_generation WHERE singleton=1"
            ).fetchone()
            if row is None:
                return "base", data_root
            current = str(row[0])
            seen: set[str] = set()
            while current not in seen:
                seen.add(current)
                generation = connection.execute(
                    "SELECT parent_generation_id,status,artifact_path FROM generations "
                    "WHERE generation_id=?", (current,)
                ).fetchone()
                if generation is None:
                    return "base", data_root
                parent, status, artifact_path = generation
                if status == "base" or parent is None:
                    if not artifact_path or artifact_path == ".":
                        return current, data_root
                    base_root = (data_root / artifact_path).resolve()
                    if data_root not in base_root.parents:
                        raise BaseIdentityMismatchError(
                            "active corpus generation path escapes the configured data root"
                        )
                    if not base_root.is_dir():
                        raise BaseIdentityMismatchError(
                            "active corpus generation directory is missing"
                        )
                    return current, base_root
                current = str(parent)
        finally:
            connection.close()
    except sqlite3.DatabaseError as error:
        raise StateDatabaseCorruptError(
            f"cannot resolve active corpus generation: {error}"
        ) from error
    raise StateDatabaseCorruptError("active generation parent chain contains a cycle")


def content_fingerprint(submission: PreparedSubmission) -> str:
    """Versioned exact-content fingerprint; metadata is intentionally excluded."""
    if not isinstance(submission, PreparedSubmission):
        raise TypeError("submission must be a PreparedSubmission")
    canonical = {
        "title": submission.normalized_title,
        "body": submission.normalized_body,
        "tags": sorted(set(_normalized_tags(submission.tags))),
    }
    return _fingerprint("codeatlas-content", CONTENT_FINGERPRINT_VERSION, canonical)


def request_fingerprint(submission: PreparedSubmission) -> str:
    """Fingerprint content plus canonical metadata for idempotency-key reuse checks."""
    if not isinstance(submission, PreparedSubmission):
        raise TypeError("submission must be a PreparedSubmission")
    canonical = {
        "content": {
            "title": submission.normalized_title,
            "body": submission.normalized_body,
            "tags": sorted(set(_normalized_tags(submission.tags))),
        },
        "metadata": {
            "score": submission.score,
            "view_count": submission.view_count,
            "creation_date": submission.creation_date,
            "accepted_answer_id": submission.accepted_answer_id,
        },
    }
    return _fingerprint("codeatlas-request", REQUEST_FINGERPRINT_VERSION, canonical)


def _fingerprint(namespace: str, version: int, canonical: dict[str, Any]) -> str:
    encoded = json.dumps(
        canonical,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    digest = hashlib.sha256()
    digest.update(f"{namespace}-v{version}\0".encode("ascii"))
    digest.update(encoded)
    return digest.hexdigest()


def _normalized_tags(tags: Iterable[str]) -> list[str]:
    normalized = []
    for tag in tags:
        if not isinstance(tag, str):
            raise InvalidStateInputError("tags must contain only strings")
        term = normalize_text(tag)
        if term:
            normalized.append(term)
    return normalized


class DynamicStateStore:
    """SQLite allocator and operation store bound to one local CodeAtlas root.

    Every public mutation opens its own connection and runs a transaction, so
    instances may safely be created independently in multiple processes.
    """

    def __init__(
        self,
        data_root: str | os.PathLike[str] | None = None,
        *,
        busy_timeout_ms: int = DEFAULT_BUSY_TIMEOUT_MS,
    ) -> None:
        if (
            isinstance(busy_timeout_ms, bool)
            or not isinstance(busy_timeout_ms, int)
            or busy_timeout_ms < 1
        ):
            raise ValueError("busy_timeout_ms must be a positive integer")

        self.data_root = resolve_data_root(data_root)
        self.state_directory = self.data_root / STATE_RELATIVE_PATH.parent
        self.database_path = self.data_root / STATE_RELATIVE_PATH
        self.base_generation_id, self.base_root = _active_base_generation(
            self.data_root, self.database_path
        )
        marker_name = (
            INITIALIZED_MARKER if self.base_generation_id == "base"
            else f".dynamic-content.{self.base_generation_id}.initialized"
        )
        self.marker_path = self.data_root / marker_name
        self.busy_timeout_ms = busy_timeout_ms

        # A new allocator performs full corpus/Lexicon cross-validation. Once
        # initialized, verify immutable base bytes against the identity already
        # recorded in SQLite and reconstruct only the document offset index.
        # This avoids re-tokenizing the entire corpus on every service instance
        # or process restart while still detecting changed source artifacts.
        if self.database_path.is_file() and self.marker_path.is_file():
            snapshot = _load_existing_base_snapshot(
                self.base_root, self.database_path, identity_root=self.data_root
            )
        else:
            snapshot = _load_base_snapshot(self.base_root, identity_root=self.data_root)
        self._base_snapshot = snapshot
        self._base_identity = snapshot.base_identity
        self._initialize(snapshot)

    def _connect(self) -> sqlite3.Connection:
        if not self.database_path.is_file():
            raise StateDatabaseMissingError(
                f"initialized allocator database is missing: {self.database_path}"
            )
        try:
            connection = sqlite3.connect(
                str(self.database_path),
                timeout=self.busy_timeout_ms / 1000,
                isolation_level=None,
            )
            connection.row_factory = sqlite3.Row
            connection.execute(f"PRAGMA busy_timeout={self.busy_timeout_ms}")
            connection.execute("PRAGMA synchronous=FULL")
            connection.execute("PRAGMA foreign_keys=ON")
            return connection
        except sqlite3.DatabaseError as error:
            raise StateDatabaseCorruptError(
                f"cannot open allocator database: {error}"
            ) from error

    def _initialize(self, snapshot: _BaseSnapshot) -> None:
        database_existed = self.database_path.exists()
        marker_existed = self.marker_path.exists()
        if marker_existed and not database_existed:
            raise StateDatabaseMissingError(
                "allocator database is missing after initialization; refusing to "
                "reconstruct reservations from published files"
            )

        self.state_directory.mkdir(parents=True, exist_ok=True)
        try:
            # WAL is selected once at initialization. Each later connection
            # inherits this mode without attempting to change it under writers.
            bootstrap_connection = sqlite3.connect(
                str(self.database_path),
                timeout=self.busy_timeout_ms / 1000,
                isolation_level=None,
            )
            bootstrap_connection.row_factory = sqlite3.Row
            bootstrap_connection.execute(f"PRAGMA busy_timeout={self.busy_timeout_ms}")
            # SQLite cannot change journal mode while another process is
            # concurrently opening/initializing the same fresh database. WAL
            # mode must be set before BEGIN IMMEDIATE, so retry only this
            # initialization pragma until the configured writer wait expires.
            deadline = time.monotonic() + max(30.0, self.busy_timeout_ms / 1000)
            while True:
                try:
                    mode = bootstrap_connection.execute(
                        "PRAGMA journal_mode=WAL"
                    ).fetchone()[0]
                    break
                except sqlite3.OperationalError as error:
                    if "locked" not in str(error).lower() or time.monotonic() >= deadline:
                        raise
                    time.sleep(0.05)
            if str(mode).lower() != "wal":
                raise StateDatabaseCorruptError(
                    f"SQLite refused WAL mode (reported {mode!r})"
                )
            bootstrap_connection.execute("PRAGMA synchronous=FULL")
            bootstrap_connection.execute("PRAGMA foreign_keys=ON")
            bootstrap_connection.execute("BEGIN IMMEDIATE")
            try:
                integrity = bootstrap_connection.execute(
                    "PRAGMA integrity_check"
                ).fetchone()[0]
                if integrity != "ok":
                    raise StateDatabaseCorruptError(
                        f"allocator integrity check failed: {integrity}"
                    )

                has_schema = bootstrap_connection.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='state_meta'"
                ).fetchone() is not None
                if has_schema:
                    self._validate_existing_database(bootstrap_connection, snapshot)
                else:
                    if database_existed:
                        raise StateDatabaseCorruptError(
                            "allocator database exists but has no recognized state schema"
                        )
                    self._create_schema(bootstrap_connection)
                    self._bootstrap(bootstrap_connection, snapshot)
                bootstrap_connection.execute("COMMIT")
            except BaseException:
                if bootstrap_connection.in_transaction:
                    bootstrap_connection.execute("ROLLBACK")
                raise
            finally:
                bootstrap_connection.close()
        except (StateDatabaseCorruptError, BaseIdentityMismatchError):
            raise
        except sqlite3.DatabaseError as error:
            raise StateDatabaseCorruptError(
                f"allocator initialization failed: {error}"
            ) from error

        self._write_or_validate_marker(snapshot.base_identity)

    @staticmethod
    def _create_schema(connection: sqlite3.Connection) -> None:
        statements = (
            """CREATE TABLE state_meta (
                   key TEXT PRIMARY KEY,
                   value TEXT NOT NULL
               )""",
            """CREATE TABLE counters (
                   name TEXT PRIMARY KEY,
                   value INTEGER NOT NULL CHECK(value >= 0)
               )""",
            """CREATE TABLE document_reservations (
                   doc_id INTEGER PRIMARY KEY CHECK(doc_id > 0),
                   operation_id TEXT NOT NULL UNIQUE,
                   created_at TEXT NOT NULL
               )""",
            """CREATE TABLE term_allocations (
                   term_id INTEGER PRIMARY KEY CHECK(term_id > 0),
                   term TEXT NOT NULL UNIQUE,
                   origin TEXT NOT NULL CHECK(origin IN ('base', 'reserved')),
                   created_at TEXT NOT NULL
               )""",
            """CREATE TABLE operations (
                   operation_id TEXT PRIMARY KEY,
                   request_fingerprint TEXT NOT NULL,
                   content_fingerprint TEXT NOT NULL,
                   doc_id INTEGER,
                   state TEXT NOT NULL CHECK(state IN ('pending', 'failed', 'duplicate', 'published')),
                   response_json TEXT,
                   created_at TEXT NOT NULL,
                   updated_at TEXT NOT NULL
               )""",
            """CREATE TABLE idempotency_keys (
                   caller_scope TEXT NOT NULL,
                   client_key TEXT NOT NULL,
                   request_fingerprint TEXT NOT NULL,
                   operation_id TEXT NOT NULL,
                   created_at TEXT NOT NULL,
                   PRIMARY KEY(caller_scope, client_key),
                   FOREIGN KEY(operation_id) REFERENCES operations(operation_id)
               )""",
            """CREATE TABLE content_fingerprints (
                   fingerprint TEXT PRIMARY KEY,
                   doc_id INTEGER NOT NULL CHECK(doc_id > 0),
                   operation_id TEXT,
                   state TEXT NOT NULL CHECK(state IN ('base', 'pending', 'published')),
                   FOREIGN KEY(operation_id) REFERENCES operations(operation_id)
               )""",
            "CREATE INDEX operations_by_content ON operations(content_fingerprint)",
            """CREATE TABLE operation_workers (
                   operation_id TEXT PRIMARY KEY,
                   lease_id TEXT NOT NULL,
                   expires_at REAL NOT NULL,
                   FOREIGN KEY(operation_id) REFERENCES operations(operation_id)
               )""",
            """CREATE TABLE generations (
                   generation_id TEXT PRIMARY KEY,
                   parent_generation_id TEXT,
                   status TEXT NOT NULL CHECK(status IN ('base','staging','promoted','published','retired')),
                   artifact_path TEXT,
                   staging_path TEXT,
                   manifest_sha256 TEXT,
                   operation_id TEXT UNIQUE,
                   created_at TEXT NOT NULL,
                   published_at TEXT,
                   retired_at TEXT,
                   FOREIGN KEY(operation_id) REFERENCES operations(operation_id)
               )""",
            """CREATE TABLE active_generation (
                   singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                   generation_id TEXT NOT NULL,
                   updated_at TEXT NOT NULL,
                   FOREIGN KEY(generation_id) REFERENCES generations(generation_id)
               )""",
            """CREATE TABLE generation_reader_leases (
                   lease_id TEXT PRIMARY KEY,
                   generation_id TEXT NOT NULL,
                   expires_at REAL NOT NULL,
                   FOREIGN KEY(generation_id) REFERENCES generations(generation_id)
               )""",
            """CREATE TABLE semantic_artifacts (
                   artifact_id TEXT PRIMARY KEY,
                   model_name TEXT NOT NULL,
                   model_version TEXT NOT NULL,
                   dimension INTEGER NOT NULL CHECK(dimension > 0),
                   source_generation_id TEXT NOT NULL,
                   artifact_path TEXT NOT NULL,
                   staging_path TEXT,
                   metadata_sha256 TEXT NOT NULL,
                   artifact_sha256 TEXT NOT NULL,
                   publication_status TEXT NOT NULL CHECK(publication_status IN ('staging','promoted','published','retired')),
                   created_at TEXT NOT NULL,
                   published_at TEXT,
                   retired_at TEXT
               )""",
            """CREATE TABLE active_semantic_reference (
                   singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                   artifact_id TEXT NOT NULL,
                   updated_at TEXT NOT NULL,
                   FOREIGN KEY(artifact_id) REFERENCES semantic_artifacts(artifact_id)
               )""",
            """CREATE TABLE semantic_state (
                   singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                   initialized INTEGER NOT NULL CHECK(initialized IN (0,1))
               )""",
            "INSERT INTO semantic_state(singleton,initialized) VALUES(1,0)",
            """CREATE TABLE semantic_reader_leases (
                   lease_id TEXT PRIMARY KEY,
                   artifact_id TEXT NOT NULL,
                   expires_at REAL NOT NULL,
                   FOREIGN KEY(artifact_id) REFERENCES semantic_artifacts(artifact_id)
               )""",
        )
        for statement in statements:
            connection.execute(statement)

    @staticmethod
    def _bootstrap(connection: sqlite3.Connection, snapshot: _BaseSnapshot) -> None:
        now = _utc_now()
        metadata = {
            "schema_version": str(SCHEMA_VERSION),
            "root_identity": snapshot.root_identity,
            "corpus_sha256": snapshot.corpus_sha256,
            "lexicon_sha256": snapshot.lexicon_sha256,
            "base_identity": snapshot.base_identity,
            "document_count": str(snapshot.document_count),
            "maximum_document_id": str(snapshot.maximum_document_id),
            "initialized_at": now,
        }
        connection.executemany(
            "INSERT INTO state_meta(key, value) VALUES(?, ?)", metadata.items()
        )
        connection.execute(
            "INSERT INTO generations(generation_id,parent_generation_id,status,artifact_path,created_at) "
            "VALUES('base',NULL,'base','.',?)",
            (now,),
        )
        connection.execute(
            "INSERT INTO active_generation(singleton,generation_id,updated_at) "
            "VALUES(1,'base',?)",
            (now,),
        )

        maximum_term_id = max(snapshot.lexicon.id_to_term, default=0)
        connection.executemany(
            "INSERT INTO counters(name, value) VALUES(?, ?)",
            (("document_id", snapshot.maximum_document_id), ("term_id", maximum_term_id)),
        )
        connection.executemany(
            "INSERT INTO term_allocations(term_id, term, origin, created_at) "
            "VALUES(?, ?, 'base', ?)",
            (
                (term_id, snapshot.lexicon.id_to_term[term_id], now)
                for term_id in sorted(snapshot.lexicon.id_to_term)
            ),
        )

        # Base corpus duplicates are represented by the lowest document ID.
        for doc_id, fingerprint in snapshot.base_fingerprints:
            connection.execute(
                "INSERT OR IGNORE INTO content_fingerprints "
                "(fingerprint, doc_id, operation_id, state) VALUES(?, ?, NULL, 'base')",
                (fingerprint, doc_id),
            )

    @staticmethod
    def _validate_existing_database(
        connection: sqlite3.Connection,
        snapshot: _BaseSnapshot,
    ) -> None:
        try:
            values = {
                row["key"]: row["value"]
                for row in connection.execute("SELECT key, value FROM state_meta")
            }
        except sqlite3.DatabaseError as error:
            raise StateDatabaseCorruptError(
                f"allocator metadata is unreadable: {error}"
            ) from error
        if values.get("schema_version") != str(SCHEMA_VERSION):
            raise StateDatabaseCorruptError(
                "allocator schema version is missing or unsupported"
            )
        # Additive Task 5 schema migration. The allocator counters remain
        # authoritative and are never reconstructed from published artifacts.
        connection.execute("""CREATE TABLE IF NOT EXISTS generations (
            generation_id TEXT PRIMARY KEY, parent_generation_id TEXT,
            status TEXT NOT NULL CHECK(status IN ('base','staging','promoted','published','retired')),
            artifact_path TEXT, staging_path TEXT, manifest_sha256 TEXT, operation_id TEXT UNIQUE,
            created_at TEXT NOT NULL, published_at TEXT, retired_at TEXT,
            FOREIGN KEY(operation_id) REFERENCES operations(operation_id))""")
        connection.execute("""CREATE TABLE IF NOT EXISTS active_generation (
            singleton INTEGER PRIMARY KEY CHECK(singleton=1), generation_id TEXT NOT NULL,
            updated_at TEXT NOT NULL, FOREIGN KEY(generation_id) REFERENCES generations(generation_id))""")
        connection.execute("""CREATE TABLE IF NOT EXISTS generation_reader_leases (
            lease_id TEXT PRIMARY KEY, generation_id TEXT NOT NULL, expires_at REAL NOT NULL,
            FOREIGN KEY(generation_id) REFERENCES generations(generation_id))""")
        connection.execute("""CREATE TABLE IF NOT EXISTS semantic_artifacts (
            artifact_id TEXT PRIMARY KEY, model_name TEXT NOT NULL, model_version TEXT NOT NULL,
            dimension INTEGER NOT NULL CHECK(dimension > 0), source_generation_id TEXT NOT NULL,
            artifact_path TEXT NOT NULL, staging_path TEXT, metadata_sha256 TEXT NOT NULL,
            artifact_sha256 TEXT NOT NULL,
            publication_status TEXT NOT NULL CHECK(publication_status IN ('staging','promoted','published','retired')),
            created_at TEXT NOT NULL, published_at TEXT, retired_at TEXT)""")
        connection.execute("""CREATE TABLE IF NOT EXISTS active_semantic_reference (
            singleton INTEGER PRIMARY KEY CHECK(singleton=1), artifact_id TEXT NOT NULL,
            updated_at TEXT NOT NULL, FOREIGN KEY(artifact_id) REFERENCES semantic_artifacts(artifact_id))""")
        connection.execute("""CREATE TABLE IF NOT EXISTS semantic_state (
            singleton INTEGER PRIMARY KEY CHECK(singleton=1),
            initialized INTEGER NOT NULL CHECK(initialized IN (0,1)))""")
        connection.execute("INSERT OR IGNORE INTO semantic_state(singleton,initialized) VALUES(1,0)")
        connection.execute("""CREATE TABLE IF NOT EXISTS operation_workers (
            operation_id TEXT PRIMARY KEY, lease_id TEXT NOT NULL, expires_at REAL NOT NULL,
            FOREIGN KEY(operation_id) REFERENCES operations(operation_id))""")
        connection.execute("""CREATE TABLE IF NOT EXISTS semantic_reader_leases (
            lease_id TEXT PRIMARY KEY, artifact_id TEXT NOT NULL, expires_at REAL NOT NULL,
            FOREIGN KEY(artifact_id) REFERENCES semantic_artifacts(artifact_id))""")
        generation_columns = {
            row["name"] for row in connection.execute("PRAGMA table_info(generations)")
        }
        if "staging_path" not in generation_columns:
            connection.execute("ALTER TABLE generations ADD COLUMN staging_path TEXT")
        if "retired_at" not in generation_columns:
            connection.execute("ALTER TABLE generations ADD COLUMN retired_at TEXT")
        expected = {
            "root_identity": snapshot.root_identity,
            "corpus_sha256": snapshot.corpus_sha256,
            "lexicon_sha256": snapshot.lexicon_sha256,
            "base_identity": snapshot.base_identity,
            "document_count": str(snapshot.document_count),
            "maximum_document_id": str(snapshot.maximum_document_id),
        }
        mismatches = [key for key, value in expected.items() if values.get(key) != value]
        if mismatches:
            raise BaseIdentityMismatchError(
                "allocator is bound to a different base root/corpus/Lexicon: "
                + ", ".join(mismatches)
            )
        connection.execute(
            "INSERT OR IGNORE INTO generations(generation_id,parent_generation_id,status,artifact_path,created_at) "
            "VALUES('base',NULL,'base','.',?)", (_utc_now(),)
        )
        connection.execute(
            "INSERT OR IGNORE INTO active_generation(singleton,generation_id,updated_at) "
            "VALUES(1,'base',?)", (_utc_now(),)
        )
        for counter in ("document_id", "term_id"):
            row = connection.execute(
                "SELECT value FROM counters WHERE name=?", (counter,)
            ).fetchone()
            if row is None or not isinstance(row["value"], int):
                raise StateDatabaseCorruptError(
                    f"allocator is missing the {counter} high-water mark"
                )
        document_high_water = int(
            connection.execute(
                "SELECT value FROM counters WHERE name='document_id'"
            ).fetchone()["value"]
        )
        term_high_water = int(
            connection.execute(
                "SELECT value FROM counters WHERE name='term_id'"
            ).fetchone()["value"]
        )
        maximum_reserved_document = connection.execute(
            "SELECT COALESCE(MAX(doc_id), 0) FROM document_reservations"
        ).fetchone()[0]
        maximum_allocated_term = connection.execute(
            "SELECT COALESCE(MAX(term_id), 0) FROM term_allocations"
        ).fetchone()[0]
        if document_high_water < max(snapshot.maximum_document_id, maximum_reserved_document):
            raise StateDatabaseCorruptError(
                "document ID high-water mark is below a base or reserved ID"
            )
        if term_high_water < max(max(snapshot.lexicon.id_to_term, default=0), maximum_allocated_term):
            raise StateDatabaseCorruptError(
                "term ID high-water mark is below a base or reserved ID"
            )
        base_terms = {
            int(row["term_id"]): row["term"]
            for row in connection.execute(
                "SELECT term_id, term FROM term_allocations WHERE origin='base'"
            )
        }
        if base_terms != snapshot.lexicon.id_to_term:
            raise BaseIdentityMismatchError(
                "allocator's seeded base term IDs do not match the current Lexicon"
            )
        collision = connection.execute(
            "SELECT doc_id FROM document_reservations WHERE doc_id<=? LIMIT 1",
            (snapshot.maximum_document_id,),
        ).fetchone()
        if collision is not None:
            raise StateDatabaseCorruptError(
                f"reserved document ID collides with the base corpus: {collision['doc_id']}"
            )

    def _write_or_validate_marker(self, base_identity: str) -> None:
        if self.marker_path.exists():
            try:
                found = self.marker_path.read_text(encoding="ascii").strip()
            except (OSError, UnicodeError) as error:
                raise StateDatabaseCorruptError(
                    f"allocator initialization marker is unreadable: {error}"
                ) from error
            if found != base_identity:
                raise BaseIdentityMismatchError(
                    "allocator initialization marker does not match the current base"
                )
            return

        # Covers a process crash after SQLite bootstrap committed but before
        # the marker was replaced. An existing valid DB remains authoritative.
        temporary = self.marker_path.with_name(
            self.marker_path.name + f".{uuid.uuid4().hex}.tmp"
        )
        try:
            with temporary.open("w", encoding="ascii", newline="\n") as handle:
                handle.write(base_identity + "\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.marker_path)
        except OSError as error:
            temporary.unlink(missing_ok=True)
            raise DynamicStateError(
                f"cannot persist allocator initialization marker: {error}"
            ) from error

    def _transaction(self):
        """Return a fresh connection with an immediate writer transaction."""
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            return connection
        except BaseException:
            connection.close()
            raise

    @staticmethod
    def _commit_close(connection: sqlite3.Connection) -> None:
        try:
            connection.execute("COMMIT")
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    @staticmethod
    def _rollback_close(connection: sqlite3.Connection) -> None:
        try:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
        finally:
            connection.close()

    def claim_submission(
        self,
        submission: PreparedSubmission,
        *,
        idempotency_key: str | None = None,
    ) -> OperationClaim:
        """Claim or replay an operation and reserve an ID only for new content.

        The caller should pass the key from the already-validated Task 1
        ``DocumentSubmission``. This layer uses the contract's fixed public
        caller namespace because authentication is not implemented.
        """
        if not isinstance(submission, PreparedSubmission):
            raise TypeError("submission must be a PreparedSubmission")
        if idempotency_key is None:
            idempotency_key = submission.idempotency_key
        if idempotency_key is not None and not isinstance(idempotency_key, str):
            raise InvalidStateInputError("idempotency_key must be a string")

        content_fp = content_fingerprint(submission)
        request_fp = request_fingerprint(submission)
        connection = self._transaction()
        try:
            if idempotency_key is not None:
                prior_key = connection.execute(
                    "SELECT request_fingerprint, operation_id FROM idempotency_keys "
                    "WHERE caller_scope=? AND client_key=?",
                    (PUBLIC_CALLER_SCOPE, idempotency_key),
                ).fetchone()
                if prior_key is not None:
                    if prior_key["request_fingerprint"] != request_fp:
                        raise IdempotencyConflictError(
                            "idempotency key was already used for a different request"
                        )
                    row = self._operation_row(connection, prior_key["operation_id"])
                    self._commit_close(connection)
                    return _operation_claim(row, created=False, replayed=True)

            existing_content = connection.execute(
                "SELECT doc_id, operation_id, state FROM content_fingerprints "
                "WHERE fingerprint=?",
                (content_fp,),
            ).fetchone()
            if existing_content is not None:
                if existing_content["state"] == "pending":
                    operation_id = existing_content["operation_id"]
                    if operation_id is None:
                        raise StateDatabaseCorruptError(
                            "pending content fingerprint has no owning operation"
                        )
                    if idempotency_key is not None:
                        self._insert_idempotency_alias(
                            connection, idempotency_key, request_fp, operation_id
                        )
                    row = self._operation_row(connection, operation_id)
                    self._commit_close(connection)
                    return _operation_claim(
                        row,
                        created=False,
                        duplicate=True,
                        duplicate_of=int(existing_content["doc_id"]),
                    )

                operation_id = uuid.uuid4().hex
                doc_id = int(existing_content["doc_id"])
                response = {
                    "operation_id": operation_id,
                    "doc_id": doc_id,
                    "status": "duplicate",
                    "duplicate": True,
                    "duplicate_of": doc_id,
                }
                now = _utc_now()
                connection.execute(
                    "INSERT INTO operations(operation_id, request_fingerprint, "
                    "content_fingerprint, doc_id, state, response_json, created_at, updated_at) "
                    "VALUES(?, ?, ?, ?, 'duplicate', ?, ?, ?)",
                    (
                        operation_id,
                        request_fp,
                        content_fp,
                        doc_id,
                        _json_dumps(response),
                        now,
                        now,
                    ),
                )
                if idempotency_key is not None:
                    self._insert_idempotency_alias(
                        connection, idempotency_key, request_fp, operation_id
                    )
                row = self._operation_row(connection, operation_id)
                self._commit_close(connection)
                return _operation_claim(
                    row,
                    created=True,
                    duplicate=True,
                    duplicate_of=doc_id,
                )

            operation_id = uuid.uuid4().hex
            now = _utc_now()
            counter = connection.execute(
                "SELECT value FROM counters WHERE name='document_id'"
            ).fetchone()
            if counter is None:
                raise StateDatabaseCorruptError("document ID high-water mark is missing")
            doc_id = int(counter["value"]) + 1
            connection.execute(
                "UPDATE counters SET value=? WHERE name='document_id'", (doc_id,)
            )
            connection.execute(
                "INSERT INTO document_reservations(doc_id, operation_id, created_at) "
                "VALUES(?, ?, ?)",
                (doc_id, operation_id, now),
            )
            connection.execute(
                "INSERT INTO operations(operation_id, request_fingerprint, "
                "content_fingerprint, doc_id, state, response_json, created_at, updated_at) "
                "VALUES(?, ?, ?, ?, 'pending', NULL, ?, ?)",
                (operation_id, request_fp, content_fp, doc_id, now, now),
            )
            connection.execute(
                "INSERT INTO content_fingerprints(fingerprint, doc_id, operation_id, state) "
                "VALUES(?, ?, ?, 'pending')",
                (content_fp, doc_id, operation_id),
            )
            if idempotency_key is not None:
                self._insert_idempotency_alias(
                    connection, idempotency_key, request_fp, operation_id
                )
            row = self._operation_row(connection, operation_id)
            self._commit_close(connection)
            return _operation_claim(row, created=True)
        except BaseException:
            if connection.in_transaction:
                self._rollback_close(connection)
            else:
                connection.close()
            raise

    @staticmethod
    def _insert_idempotency_alias(
        connection: sqlite3.Connection,
        key: str,
        fingerprint: str,
        operation_id: str,
    ) -> None:
        connection.execute(
            "INSERT INTO idempotency_keys(caller_scope, client_key, request_fingerprint, "
            "operation_id, created_at) VALUES(?, ?, ?, ?, ?)",
            (PUBLIC_CALLER_SCOPE, key, fingerprint, operation_id, _utc_now()),
        )

    @staticmethod
    def _operation_row(connection: sqlite3.Connection, operation_id: str) -> sqlite3.Row:
        row = connection.execute(
            "SELECT operation_id, doc_id, state, request_fingerprint, "
            "content_fingerprint, response_json FROM operations WHERE operation_id=?",
            (operation_id,),
        ).fetchone()
        if row is None:
            raise StateDatabaseCorruptError(
                f"idempotency entry references missing operation {operation_id}"
            )
        return row

    def get_operation(self, operation_id: str) -> OperationClaim:
        if not isinstance(operation_id, str) or not operation_id:
            raise InvalidStateInputError("operation_id must be a non-empty string")
        connection = self._connect()
        try:
            row = self._operation_row(connection, operation_id)
            return _operation_claim(row, created=False)
        except sqlite3.DatabaseError as error:
            raise StateDatabaseCorruptError(f"cannot read operation: {error}") from error
        finally:
            connection.close()

    @contextmanager
    def operation_worker(self, operation_id: str, *, lease_seconds: float = 90.0):
        """Acquire an inter-process work lease and yield its fencing token.

        The yielded object is false only when another worker owns the operation.
        A token must be supplied to publication/recovery mutations so an expired
        worker cannot commit after a replacement worker takes over.
        """
        if not isinstance(operation_id, str) or not operation_id:
            raise InvalidStateInputError("operation_id must be a non-empty string")
        if isinstance(lease_seconds, bool) or not isinstance(lease_seconds, (int, float)) or lease_seconds <= 0:
            raise InvalidStateInputError("lease_seconds must be positive")
        lease_id = uuid.uuid4().hex
        connection = self._transaction()
        try:
            connection.execute(
                "DELETE FROM operation_workers WHERE operation_id=? AND expires_at<=?",
                (operation_id, time.time()),
            )
            operation = connection.execute(
                "SELECT state FROM operations WHERE operation_id=?", (operation_id,)
            ).fetchone()
            if operation is None:
                raise OperationNotFoundError(operation_id)
            if operation["state"] != "pending":
                self._commit_close(connection)
                yield None
                return
            try:
                connection.execute(
                    "INSERT INTO operation_workers(operation_id,lease_id,expires_at) VALUES(?,?,?)",
                    (operation_id, lease_id, time.time() + lease_seconds),
                )
            except sqlite3.IntegrityError:
                self._commit_close(connection)
                yield None
                return
            self._commit_close(connection)
        except BaseException:
            if connection.in_transaction:
                self._rollback_close(connection)
            else:
                connection.close()
            raise

        stopped = threading.Event()

        def heartbeat() -> None:
            while not stopped.wait(max(0.1, lease_seconds / 3)):
                try:
                    conn = self._transaction()
                    conn.execute(
                        "UPDATE operation_workers SET expires_at=? WHERE operation_id=? AND lease_id=?",
                        (time.time() + lease_seconds, operation_id, lease_id),
                    )
                    self._commit_close(conn)
                except Exception:
                    return

        thread = threading.Thread(target=heartbeat, daemon=True)
        thread.start()
        try:
            yield OperationWorkerLease(operation_id, lease_id)
        finally:
            stopped.set()
            thread.join(timeout=max(1.0, lease_seconds))
            conn = self._transaction()
            try:
                conn.execute(
                    "DELETE FROM operation_workers WHERE operation_id=? AND lease_id=?",
                    (operation_id, lease_id),
                )
                self._commit_close(conn)
            except BaseException:
                if conn.in_transaction:
                    self._rollback_close(conn)
                raise

    @staticmethod
    def assert_operation_worker_in_transaction(
        connection: sqlite3.Connection,
        operation_id: str,
        lease_id: str | None,
    ) -> None:
        """Fence a worker mutation against a replacement or expired lease."""
        if lease_id is None:
            return
        row = connection.execute(
            "SELECT lease_id,expires_at FROM operation_workers WHERE operation_id=?",
            (operation_id,),
        ).fetchone()
        if (
            row is None
            or row["lease_id"] != lease_id
            or float(row["expires_at"]) <= time.time()
        ):
            raise InvalidStateInputError("operation worker lease is no longer current")

    def fail_operation_in_transaction(
        self,
        connection: sqlite3.Connection,
        operation_id: str,
        response: dict[str, Any],
    ) -> OperationClaim:
        """Fail a pending operation within its caller's atomic recovery transaction."""
        if not isinstance(connection, sqlite3.Connection) or not connection.in_transaction:
            raise InvalidStateInputError(
                "operation failure requires an active SQLite transaction"
            )
        if not isinstance(response, dict):
            raise InvalidStateInputError("response must be a JSON object")
        row = self._operation_row(connection, operation_id)
        if row["state"] != "pending":
            raise InvalidStateInputError(
                f"only pending operations can fail (state={row['state']!r})"
            )
        cursor = connection.execute(
            "DELETE FROM content_fingerprints WHERE operation_id=? AND state='pending'",
            (operation_id,),
        )
        if cursor.rowcount != 1:
            raise StateDatabaseCorruptError(
                f"pending operation {operation_id} has no pending content fingerprint"
            )
        connection.execute(
            "UPDATE operations SET state='failed', response_json=?, updated_at=? "
            "WHERE operation_id=? AND state='pending'",
            (_json_dumps(response), _utc_now(), operation_id),
        )
        return _operation_claim(self._operation_row(connection, operation_id), created=False)

    def fail_operation(
        self,
        operation_id: str,
        response: dict[str, Any],
    ) -> OperationClaim:
        """Persist a terminal failure while permanently retaining its reservation."""
        if not isinstance(response, dict):
            raise InvalidStateInputError("response must be a JSON object")
        encoded = _json_dumps(response)
        connection = self._transaction()
        try:
            row = self._operation_row(connection, operation_id)
            if row["state"] != "pending":
                raise InvalidStateInputError(
                    f"only pending operations can fail (state={row['state']!r})"
                )
            deleted = connection.execute(
                "DELETE FROM content_fingerprints WHERE operation_id=? AND state='pending'",
                (operation_id,),
            )
            if deleted.rowcount != 1:
                raise StateDatabaseCorruptError(
                    f"pending operation {operation_id} has no pending content fingerprint"
                )
            connection.execute(
                "UPDATE operations SET state='failed', response_json=?, updated_at=? "
                "WHERE operation_id=?",
                (encoded, _utc_now(), operation_id),
            )
            updated = self._operation_row(connection, operation_id)
            self._commit_close(connection)
            return _operation_claim(updated, created=False)
        except BaseException:
            if connection.in_transaction:
                self._rollback_close(connection)
            else:
                connection.close()
            raise

    def mark_operation_published_in_transaction(
        self,
        connection: sqlite3.Connection,
        operation_id: str,
        response: dict[str, Any],
    ) -> None:
        """Mark a pending operation published inside its generation commit.

        The caller must update the active-generation pointer using this same
        SQLite connection and transaction before committing. This method does
        not open or commit a transaction on its own.
        """
        if not isinstance(connection, sqlite3.Connection) or not connection.in_transaction:
            raise InvalidStateInputError(
                "publication must use an active SQLite transaction"
            )
        connection.row_factory = sqlite3.Row
        database_paths = connection.execute("PRAGMA database_list").fetchall()
        main_path = next((row["file"] for row in database_paths if row["name"] == "main"), "")
        if not main_path or Path(main_path).resolve() != self.database_path.resolve():
            raise InvalidStateInputError(
                "publication connection must target this allocator database"
            )
        if not isinstance(response, dict):
            raise InvalidStateInputError("response must be a JSON object")
        encoded = _json_dumps(response)
        row = self._operation_row(connection, operation_id)
        if row["state"] != "pending":
            raise InvalidStateInputError(
                f"only pending operations can publish (state={row['state']!r})"
            )
        connection.execute(
            "UPDATE operations SET state='published', response_json=?, updated_at=? "
            "WHERE operation_id=?",
            (encoded, _utc_now(), operation_id),
        )
        cursor = connection.execute(
            "UPDATE content_fingerprints SET state='published' "
            "WHERE operation_id=? AND state='pending'",
            (operation_id,),
        )
        if cursor.rowcount != 1:
            raise StateDatabaseCorruptError(
                f"pending operation {operation_id} has no pending content fingerprint"
            )

    def reserve_term_ids(self, terms: Iterable[str]) -> dict[str, int]:
        """Reserve stable IDs in sorted order; these are not searchable Lexicon entries."""
        if isinstance(terms, (str, bytes, bytearray)):
            raise InvalidStateInputError("terms must be an iterable of term strings")
        try:
            iterator = iter(terms)
        except TypeError as error:
            raise InvalidStateInputError("terms must be iterable") from error
        normalized_terms: set[str] = set()
        for raw_term in iterator:
            if not isinstance(raw_term, str):
                raise InvalidStateInputError("each term must be a string")
            term = normalize_text(raw_term).strip()
            if not term:
                raise InvalidStateInputError("terms must not be empty")
            normalized_terms.add(term)

        ordered_terms = sorted(normalized_terms)
        connection = self._transaction()
        try:
            counter = connection.execute(
                "SELECT value FROM counters WHERE name='term_id'"
            ).fetchone()
            if counter is None:
                raise StateDatabaseCorruptError("term ID high-water mark is missing")
            high_water = int(counter["value"])
            output: dict[str, int] = {}
            for term in ordered_terms:
                existing = connection.execute(
                    "SELECT term_id FROM term_allocations WHERE term=?", (term,)
                ).fetchone()
                if existing is not None:
                    output[term] = int(existing["term_id"])
                    continue
                high_water += 1
                connection.execute(
                    "INSERT INTO term_allocations(term_id, term, origin, created_at) "
                    "VALUES(?, ?, 'reserved', ?)",
                    (high_water, term, _utc_now()),
                )

                output[term] = high_water
            connection.execute(
                "UPDATE counters SET value=? WHERE name='term_id'", (high_water,)
            )
            self._commit_close(connection)
            return output
        except BaseException:
            if connection.in_transaction:
                self._rollback_close(connection)
            else:
                connection.close()
            raise

    def update_published_operation_response(
        self, operation_id: str, updates: dict[str, Any]
    ) -> None:
        """Merge post-publication status details into an indexed operation."""
        if not isinstance(updates, dict):
            raise InvalidStateInputError("updates must be a JSON object")
        connection = self._transaction()
        try:
            row = self._operation_row(connection, operation_id)
            if row["state"] != "published":
                raise InvalidStateInputError("only published operations may be updated")
            current = json.loads(row["response_json"] or "{}")
            if not isinstance(current, dict):
                raise StateDatabaseCorruptError("published operation response is not an object")
            current.update(updates)
            connection.execute(
                "UPDATE operations SET response_json=?, updated_at=? WHERE operation_id=?",
                (_json_dumps(current), _utc_now(), operation_id),
            )
            self._commit_close(connection)
        except BaseException:
            if connection.in_transaction:
                self._rollback_close(connection)
            raise

    def get_allocated_term_id(self, term: str) -> int | None:
        """Allocator-only lookup; reserved results must not be used as search visibility."""
        if not isinstance(term, str):
            raise InvalidStateInputError("term must be a string")
        normalized = normalize_text(term).strip()
        if not normalized:
            return None
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT term_id FROM term_allocations WHERE term=?", (normalized,)
            ).fetchone()
            return None if row is None else int(row["term_id"])
        except sqlite3.DatabaseError as error:
            raise StateDatabaseCorruptError(f"cannot read term allocation: {error}") from error
        finally:
            connection.close()

    def high_water_marks(self) -> tuple[int, int]:
        """Return ``(document_id, term_id)`` reservation high-water marks."""
        connection = self._connect()
        try:
            values = {
                row["name"]: int(row["value"])
                for row in connection.execute("SELECT name, value FROM counters")
            }
            if "document_id" not in values or "term_id" not in values:
                raise StateDatabaseCorruptError("allocator high-water mark is missing")
            return values["document_id"], values["term_id"]
        except sqlite3.DatabaseError as error:
            raise StateDatabaseCorruptError(f"cannot read allocator counters: {error}") from error
        finally:
            connection.close()


def _operation_claim(
    row: sqlite3.Row,
    *,
    created: bool,
    replayed: bool = False,
    duplicate: bool = False,
    duplicate_of: int | None = None,
) -> OperationClaim:
    raw_response = row["response_json"]
    try:
        response = None if raw_response is None else json.loads(raw_response)
    except (TypeError, json.JSONDecodeError) as error:
        raise StateDatabaseCorruptError(
            f"operation {row['operation_id']} has malformed response JSON"
        ) from error
    return OperationClaim(
        operation_id=row["operation_id"],
        document_id=None if row["doc_id"] is None else int(row["doc_id"]),
        state=row["state"],
        request_fingerprint=row["request_fingerprint"],
        content_fingerprint=row["content_fingerprint"],
        created=created,
        replayed=replayed,
        duplicate=duplicate or row["state"] == "duplicate",
        duplicate_of=duplicate_of,
        response=response,
    )


def _load_base_snapshot(
    data_root: Path, *, identity_root: Path | None = None
) -> _BaseSnapshot:
    identity_root = (identity_root or data_root).resolve()
    documents_path = data_root / "data" / "processed" / "documents.jsonl"
    lexicon_path = data_root / "indexes" / "lexicon" / "lexicon.jsonl"
    if not documents_path.is_file():
        raise DynamicStateError(f"base corpus is missing: {documents_path}")
    if not lexicon_path.is_file():
        raise DynamicStateError(f"base Lexicon is missing: {lexicon_path}")

    try:
        lexicon = Lexicon.load(data_root)
    except (OSError, ValueError) as error:
        raise DynamicStateError(f"base Lexicon is invalid: {error}") from error

    corpus_digest = hashlib.sha256()
    seen_doc_ids: set[int] = set()
    observed_document_frequencies: Counter[str] = Counter()
    fingerprints: list[tuple[int, str]] = []
    document_offsets: dict[int, int] = {}
    document_metadata: dict[int, dict[str, int]] = {}
    maximum_document_id = 0
    document_count = 0
    byte_offset = 0
    try:
        with documents_path.open("rb") as source:
            for line_number, line in enumerate(source, start=1):
                line_offset = byte_offset
                byte_offset += len(line)
                corpus_digest.update(line)
                if not line.strip():
                    continue
                try:
                    document = json.loads(line)
                except (UnicodeDecodeError, json.JSONDecodeError) as error:
                    raise DynamicStateError(
                        f"base corpus line {line_number} is invalid JSON"
                    ) from error
                if not isinstance(document, dict):
                    raise DynamicStateError(
                        f"base corpus line {line_number} must be an object"
                    )
                doc_id = document.get("doc_id")
                if isinstance(doc_id, bool) or not isinstance(doc_id, int) or doc_id <= 0:
                    raise DynamicStateError(
                        f"base corpus line {line_number} has an invalid doc_id"
                    )
                if doc_id in seen_doc_ids:
                    raise DynamicStateError(
                        f"base corpus contains duplicate doc_id {doc_id}"
                    )
                if not isinstance(document.get("title"), str) or not isinstance(
                    document.get("body"), str
                ):
                    raise DynamicStateError(
                        f"base corpus line {line_number} requires string title and body"
                    )
                tags = document.get("tags")
                if not isinstance(tags, list) or any(not isinstance(tag, str) for tag in tags):
                    raise DynamicStateError(
                        f"base corpus line {line_number} has invalid tags"
                    )
                title_tokens = document.get("title_tokens")
                body_tokens = document.get("body_tokens")
                tag_tokens = document.get("tag_tokens")
                if not isinstance(title_tokens, list) or any(
                    not isinstance(token, str) for token in title_tokens
                ):
                    raise DynamicStateError(
                        f"base corpus line {line_number} has invalid title_tokens"
                    )
                if not isinstance(body_tokens, list) or any(
                    not isinstance(token, str) for token in body_tokens
                ):
                    raise DynamicStateError(
                        f"base corpus line {line_number} has invalid body_tokens"
                    )
                if not isinstance(tag_tokens, list) or any(
                    not isinstance(token, str) for token in tag_tokens
                ):
                    raise DynamicStateError(
                        f"base corpus line {line_number} has invalid tag_tokens"
                    )
                if title_tokens != tokenize(document["title"]):
                    raise DynamicStateError(
                        f"base corpus line {line_number} title_tokens do not match title"
                    )
                if body_tokens != tokenize(document["body"]):
                    raise DynamicStateError(
                        f"base corpus line {line_number} body_tokens do not match body"
                    )
                expected_tag_tokens = [
                    normalized for tag in tags if (normalized := normalize_text(tag))
                ]
                if tag_tokens != expected_tag_tokens:
                    raise DynamicStateError(
                        f"base corpus line {line_number} tag_tokens do not match tags"
                    )
                document_terms = set(title_tokens + body_tokens + tag_tokens)
                for term in document_terms:
                    if not term or term != term.strip().lower():
                        raise DynamicStateError(
                            f"base corpus line {line_number} contains a non-normalized searchable term"
                        )
                    if term not in lexicon.term_to_id:
                        raise DynamicStateError(
                            f"base corpus line {line_number} contains term absent from base Lexicon"
                        )
                    observed_document_frequencies[term] += 1
                seen_doc_ids.add(doc_id)
                document_offsets[doc_id] = line_offset
                document_metadata[doc_id] = {
                    "score": _integer_metadata(document.get("score", 0), "score"),
                    "view_count": _integer_metadata(document.get("view_count", 0), "view_count"),
                }
                maximum_document_id = max(maximum_document_id, doc_id)
                document_count += 1
                fingerprints.append((doc_id, _fingerprint_base_document(document)))
    except OSError as error:
        raise DynamicStateError(f"cannot read base corpus: {error}") from error

    if document_count == 0 and lexicon.term_to_id:
        raise DynamicStateError("base Lexicon contains terms but base corpus is empty")
    for term_id, term in lexicon.id_to_term.items():
        actual_df = observed_document_frequencies.get(term, 0)
        recorded_df = lexicon.document_frequency[term_id]
        if recorded_df > document_count:
            raise DynamicStateError(
                f"base Lexicon document frequency for term_id {term_id} exceeds corpus document count"
            )
        if actual_df != recorded_df:
            raise DynamicStateError(
                f"base Lexicon document frequency mismatch for term_id {term_id}: "
                f"recorded {recorded_df}, observed {actual_df}"
            )
    if set(observed_document_frequencies) != set(lexicon.term_to_id):
        raise DynamicStateError("base corpus searchable terms do not match base Lexicon vocabulary")

    lexicon_digest = hashlib.sha256()
    try:
        with lexicon_path.open("rb") as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                lexicon_digest.update(chunk)
    except OSError as error:
        raise DynamicStateError(f"cannot read base Lexicon: {error}") from error

    root_identity = os.path.normcase(str(identity_root))
    corpus_sha256 = corpus_digest.hexdigest()
    lexicon_sha256 = lexicon_digest.hexdigest()
    identity_data = {
        "root": root_identity,
        "corpus_sha256": corpus_sha256,
        "lexicon_sha256": lexicon_sha256,
        "document_count": document_count,
        "maximum_document_id": maximum_document_id,
        "maximum_term_id": max(lexicon.id_to_term, default=0),
    }
    base_identity = _fingerprint("codeatlas-base", 1, identity_data)
    return _BaseSnapshot(
        root_identity=root_identity,
        corpus_sha256=corpus_sha256,
        lexicon_sha256=lexicon_sha256,
        base_identity=base_identity,
        document_count=document_count,
        maximum_document_id=maximum_document_id,
        document_offsets=document_offsets,
        document_metadata=document_metadata,
        lexicon=lexicon,
        base_fingerprints=sorted(fingerprints),
    )


def _load_existing_base_snapshot(
    data_root: Path,
    database_path: Path,
    *,
    identity_root: Path | None = None,
) -> _BaseSnapshot:
    """Verify an existing base by content digest without repeating token checks."""
    identity_root = (identity_root or data_root).resolve()
    documents_path = data_root / "data" / "processed" / "documents.jsonl"
    lexicon_path = data_root / "indexes" / "lexicon" / "lexicon.jsonl"
    try:
        uri = database_path.resolve().as_uri() + "?mode=ro"
        connection = sqlite3.connect(uri, uri=True)
        try:
            values = {
                row[0]: row[1]
                for row in connection.execute("SELECT key, value FROM state_meta")
            }
        finally:
            connection.close()
    except (OSError, sqlite3.DatabaseError) as error:
        raise StateDatabaseCorruptError(
            f"cannot read initialized allocator metadata: {error}"
        ) from error

    if values.get("schema_version") != str(SCHEMA_VERSION):
        raise StateDatabaseCorruptError("allocator schema version is missing or unsupported")
    if not documents_path.is_file() or not lexicon_path.is_file():
        raise BaseIdentityMismatchError("initialized allocator base artifacts are missing")

    try:
        lexicon = Lexicon.load(data_root)
        lexicon_digest = hashlib.sha256()
        with lexicon_path.open("rb") as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                lexicon_digest.update(chunk)

        corpus_digest = hashlib.sha256()
        document_offsets: dict[int, int] = {}
        document_metadata: dict[int, dict[str, int]] = {}
        maximum_document_id = 0
        byte_offset = 0
        with documents_path.open("rb") as source:
            for line_number, line in enumerate(source, start=1):
                line_offset = byte_offset
                byte_offset += len(line)
                corpus_digest.update(line)
                if not line.strip():
                    continue
                try:
                    document = json.loads(line)
                except (UnicodeDecodeError, json.JSONDecodeError) as error:
                    raise BaseIdentityMismatchError(
                        f"base corpus line {line_number} is invalid JSON"
                    ) from error
                doc_id = document.get("doc_id") if isinstance(document, dict) else None
                if isinstance(doc_id, bool) or not isinstance(doc_id, int) or doc_id <= 0:
                    raise BaseIdentityMismatchError(
                        f"base corpus line {line_number} has an invalid doc_id"
                    )
                if doc_id in document_offsets:
                    raise BaseIdentityMismatchError(
                        f"base corpus contains duplicate doc_id {doc_id}"
                    )
                document_offsets[doc_id] = line_offset
                document_metadata[doc_id] = {
                    "score": _integer_metadata(document.get("score", 0), "score"),
                    "view_count": _integer_metadata(document.get("view_count", 0), "view_count"),
                }
                maximum_document_id = max(maximum_document_id, doc_id)
    except (OSError, ValueError) as error:
        if isinstance(error, BaseIdentityMismatchError):
            raise
        raise BaseIdentityMismatchError(
            f"cannot validate initialized base artifacts: {error}"
        ) from error

    document_count = len(document_offsets)
    root_identity = os.path.normcase(str(identity_root))
    corpus_sha256 = corpus_digest.hexdigest()
    lexicon_sha256 = lexicon_digest.hexdigest()
    try:
        recorded_count = int(values["document_count"])
        recorded_maximum_id = int(values["maximum_document_id"])
    except (KeyError, ValueError) as error:
        raise StateDatabaseCorruptError(
            "allocator metadata is missing valid base corpus dimensions"
        ) from error
    if (
        values.get("root_identity") != root_identity
        or values.get("corpus_sha256") != corpus_sha256
        or values.get("lexicon_sha256") != lexicon_sha256
        or recorded_count != document_count
        or recorded_maximum_id != maximum_document_id
    ):
        raise BaseIdentityMismatchError(
            "allocator is bound to a different base root/corpus/Lexicon"
        )

    identity_data = {
        "root": root_identity,
        "corpus_sha256": corpus_sha256,
        "lexicon_sha256": lexicon_sha256,
        "document_count": document_count,
        "maximum_document_id": maximum_document_id,
        "maximum_term_id": max(lexicon.id_to_term, default=0),
    }
    base_identity = _fingerprint("codeatlas-base", 1, identity_data)
    if values.get("base_identity") != base_identity:
        raise BaseIdentityMismatchError("allocator base identity does not match current artifacts")

    return _BaseSnapshot(
        root_identity=root_identity,
        corpus_sha256=corpus_sha256,
        lexicon_sha256=lexicon_sha256,
        base_identity=base_identity,
        document_count=document_count,
        maximum_document_id=maximum_document_id,
        document_offsets=document_offsets,
        document_metadata=document_metadata,
        lexicon=lexicon,
        base_fingerprints=[],
    )


def _fingerprint_base_document(document: dict[str, Any]) -> str:
    title = document.get("title", "")
    body = document.get("body", "")
    normalized_title = document.get("normalized_title")
    normalized_body = document.get("normalized_body")
    if normalized_title is None:
        normalized_title = normalize_text(title)
    if normalized_body is None:
        normalized_body = normalize_text(body)
    if not isinstance(normalized_title, str) or not isinstance(normalized_body, str):
        raise DynamicStateError("base corpus normalized fields must be strings when present")
    if normalized_title != normalize_text(title) or normalized_body != normalize_text(body):
        raise DynamicStateError("base corpus normalized fields do not match cleaned text")
    canonical = {
        "title": normalized_title,
        "body": normalized_body,
        "tags": sorted(set(_normalized_tags(document.get("tags", [])))),
    }
    return _fingerprint("codeatlas-content", CONTENT_FINGERPRINT_VERSION, canonical)


def _integer_metadata(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise DynamicStateError(f"base document metadata {field!r} must be an integer")
    if field == "view_count" and value < 0:
        raise DynamicStateError("base document metadata 'view_count' must be non-negative")
    return value


def _json_dumps(value: dict[str, Any]) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    except (TypeError, ValueError) as error:
        raise InvalidStateInputError(f"response must be JSON serializable: {error}") from error


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")
