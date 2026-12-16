"""Validated full-corpus generation publication over the SQLite active pointer.

Full generations are copied into immutable directories before publication. The
existing ``active_generation`` row remains the sole visibility authority and is
switched in one FULL-synchronous SQLite transaction together with allocator
identity and semantic-reference state.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from .barrels import (
    DEFAULT_METADATA_FILENAME,
    BarrelMetadata,
    BarrelStorage,
)
from .forward_index import ForwardIndex
from .generation_publication import (
    PublicationError,
    _directory_digest,
    _flush_directory,
    _flush_tree_directories,
)
from .inverted_index import InvertedIndex
from .lexicon import Lexicon

if TYPE_CHECKING:
    from .generation_publication import GenerationPublisher


class FullGenerationValidationError(PublicationError):
    """A full-generation candidate is incomplete or inconsistent."""


@dataclass(frozen=True)
class ValidatedFullGeneration:
    generation_id: str
    candidate_directory: Path
    manifest_sha256: str
    base_snapshot: object
    semantic_model: object
    semantic_metadata: dict


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe_child(root: Path, relative: str) -> Path:
    path = Path(relative)
    if path.is_absolute() or not relative or ".." in path.parts:
        raise FullGenerationValidationError(f"unsafe artifact path: {relative!r}")
    unresolved = root / path
    cursor = root
    for component in path.parts:
        cursor = cursor / component
        if cursor.is_symlink():
            raise FullGenerationValidationError(
                f"symlink artifact paths are not allowed: {relative!r}"
            )
    target = unresolved.resolve()
    if target != root and root not in target.parents:
        raise FullGenerationValidationError(f"artifact path escapes generation: {relative!r}")
    return target


def _manifest_files(
    root: Path,
    manifest: dict,
    *,
    manifest_filename: str = "generation_manifest.json",
    allow_unlisted: bool = False,
) -> list[dict]:
    artifacts = manifest.get("artifacts")
    if not isinstance(artifacts, list) or not artifacts:
        raise FullGenerationValidationError("manifest has no artifact checksum list")
    seen: set[str] = set()
    validated: list[dict] = []
    for artifact in artifacts:
        if not isinstance(artifact, dict):
            raise FullGenerationValidationError("manifest artifact entry must be an object")
        relative = artifact.get("path")
        digest = artifact.get("sha256")
        size = artifact.get("size_bytes")
        if (
            not isinstance(relative, str)
            or relative in seen
            or not isinstance(digest, str)
            or not re.fullmatch(r"[0-9a-f]{64}", digest)
            or isinstance(size, bool)
            or not isinstance(size, int)
            or size < 0
        ):
            raise FullGenerationValidationError("manifest has an invalid or duplicate artifact entry")
        seen.add(relative)
        path = _safe_child(root, relative)
        if path.is_symlink() or not path.is_file():
            raise FullGenerationValidationError(f"manifest artifact is missing or not a file: {relative}")
        if path.stat().st_size != size or _sha256(path) != digest:
            raise FullGenerationValidationError(f"manifest checksum or size mismatch: {relative}")
        validated.append({"path": relative, "size_bytes": size, "sha256": digest})
    if any(item.is_symlink() for item in root.rglob("*")):
        raise FullGenerationValidationError("generation directories may not contain symlinks")
    actual = {
        item.relative_to(root).as_posix()
        for item in root.rglob("*")
        if item.is_file() and item.relative_to(root).as_posix() != manifest_filename
    }
    if seen - actual or (not allow_unlisted and actual - seen):
        missing = sorted(seen - actual)
        unlisted = sorted(actual - seen)
        raise FullGenerationValidationError(
            f"manifest artifact set differs from directory (missing={missing[:3]}, "
            f"unlisted={unlisted[:3]})"
        )
    return validated


def _load_manifest(
    root: Path, *, allow_unlisted: bool = True
) -> tuple[dict, list[dict], str]:
    path = root / "generation_manifest.json"
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise FullGenerationValidationError("generation_manifest.json is missing or invalid") from error
    generation_id = manifest.get("generation_id") if isinstance(manifest, dict) else None
    if not isinstance(generation_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", generation_id):
        raise FullGenerationValidationError("manifest generation_id is invalid")
    files = _manifest_files(root, manifest, allow_unlisted=allow_unlisted)
    return manifest, files, _sha256(path)


class FullCorpusPublisher:
    """Publish immutable full corpus generations using the active SQLite row."""

    def __init__(self, publisher: "GenerationPublisher") -> None:
        self.publisher = publisher
        self.store = publisher.store
        self.root = self.store.data_root
        self.generations_directory = self.root / "indexes" / "corpus-generations"

    def validate(self, candidate_directory: str | os.PathLike[str]) -> ValidatedFullGeneration:
        """Validate every candidate checksum and cross-index relationship read-only."""
        from ..dynamic_state import _load_base_snapshot
        from ..semantic.embedding_storage import load_embeddings
        from ..semantic.lsa_model import load_query_model
        from ..autocomplete.trie_storage import load_trie

        root = Path(candidate_directory).expanduser().resolve()
        manifest, artifacts, manifest_sha = _load_manifest(root)
        generation_id = manifest["generation_id"]
        expected_runtime_id = manifest.get("runtime_content_generation_id")
        if expected_runtime_id not in ("base", generation_id):
            raise FullGenerationValidationError("manifest runtime generation identity is incompatible")

        try:
            base = _load_base_snapshot(root, identity_root=self.root)
            lexicon = Lexicon.load(root)
            forward = ForwardIndex.load(root, lexicon)
            forward.validate(lexicon)
            forward.verify_document_frequencies(lexicon)
            if set(forward.doc_ids()) != set(base.document_offsets):
                raise ValueError("Forward Index document IDs differ from the corpus")

            inverted = InvertedIndex.load(root, lexicon)

            def forward_records():
                for doc_id in forward.doc_ids():
                    yield {
                        "doc_id": doc_id,
                        "terms": [entry.to_dict() for entry in forward.get_document_terms(doc_id)],
                    }

            inverted.validate_against_forward_records(forward_records())
            barrels_dir = root / "indexes" / "barrels"
            metadata = BarrelMetadata.load(barrels_dir / DEFAULT_METADATA_FILENAME)
            storage = BarrelStorage(barrels_dir)
            barrel_terms = barrel_postings = 0
            barrel_term_ids = set()
            for entry in metadata.to_dict()["barrels"]:
                barrel_path = barrels_dir / entry["file"]
                summary = storage.validate_barrel(barrel_path)
                barrel_terms += summary.term_count
                barrel_postings += summary.posting_count
                for record in storage.iter_barrel(barrel_path):
                    term_id = record["term_id"]
                    if term_id in barrel_term_ids or term_id not in lexicon.id_to_term:
                        raise ValueError("barrels contain duplicate or unknown term IDs")
                    barrel_term_ids.add(term_id)
                    expected_postings = inverted.get_postings(term_id)
                    if record["df"] != len(expected_postings) or record["postings"] != expected_postings:
                        raise ValueError(f"barrel postings differ from Inverted Index for term_id {term_id}")
            if barrel_terms != len(lexicon.term_to_id) or barrel_terms != metadata.total_terms:
                raise ValueError("barrel terms differ from the Lexicon")
            if barrel_term_ids != set(lexicon.id_to_term):
                raise ValueError("barrel term IDs differ from the Lexicon")
            if barrel_postings != sum(len(forward.get_document_terms(doc_id)) for doc_id in forward.doc_ids()):
                # Term entries count exactly one posting per document/term.
                raise ValueError("barrel posting count differs from the Forward Index")

            semantic_dir = root / "indexes" / "semantic"
            embeddings = load_embeddings(semantic_dir)
            if set(map(int, embeddings.doc_ids)) != set(base.document_offsets):
                raise ValueError("semantic vector document IDs differ from the corpus")
            if embeddings.metadata.get("count") != base.document_count:
                raise ValueError("semantic vector count differs from the corpus")
            if embeddings.metadata.get("corpus_generation_id", "base") != expected_runtime_id:
                raise ValueError("semantic vectors identify a different source generation")
            model = load_query_model(semantic_dir, embeddings.metadata, self.root / "models")
            if (model.name, model.version, model.dimension) != (
                embeddings.metadata["model_name"],
                embeddings.metadata["model_version"],
                embeddings.metadata["dimension"],
            ):
                raise ValueError("semantic model and embeddings are incompatible")
            trie_path = root / "indexes" / "autocomplete" / "trie.jsonl"
            trie = load_trie(trie_path)
            trie_terms = dict(trie.iter_terms())
            expected_trie_terms = {
                term: lexicon.document_frequency[term_id]
                for term, term_id in lexicon.term_to_id.items()
            }
            if trie_terms != expected_trie_terms:
                raise ValueError("autocomplete Trie terms or frequencies differ from Lexicon")

            declared = manifest.get("indexes", {})
            declared_actual = {
                "forward_documents": base.document_count,
                "semantic_vectors": base.document_count,
                "lexicon_terms": len(lexicon.term_to_id),
                "barrel_count": metadata.barrel_count,
                "barrel_terms": barrel_terms,
                "barrel_postings": barrel_postings,
                "autocomplete_terms": len(trie_terms),
                "semantic_model": model.name,
                "semantic_model_version": model.version,
                "semantic_dimension": model.dimension,
            }
            if manifest.get("document_count") != base.document_count:
                raise ValueError("manifest document_count disagrees with processed corpus")
            if manifest.get("corpus_sha256") != base.corpus_sha256:
                raise ValueError("manifest corpus checksum disagrees with processed corpus")
            if declared and any(
                key in declared and declared[key] != value
                for key, value in declared_actual.items()
            ):
                raise ValueError("manifest index counts disagree with validated artifacts")
        except FullGenerationValidationError:
            raise
        except Exception as error:
            raise FullGenerationValidationError(f"full-generation validation failed: {error}") from error

        return ValidatedFullGeneration(
            generation_id, root, manifest_sha, base, model, embeddings.metadata
        )

    def publish(
        self,
        candidate_directory: str | os.PathLike[str],
        *,
        expected_active_generation_id: str,
        after_promotion: Callable[[Path], None] | None = None,
    ):
        """Promote a validated package, then atomically switch every active binding."""
        validated = self.validate(candidate_directory)
        if not isinstance(expected_active_generation_id, str) or not expected_active_generation_id:
            raise ValueError("expected_active_generation_id is required")
        if validated.generation_id in {"base", expected_active_generation_id}:
            raise FullGenerationValidationError("candidate ID conflicts with an existing generation")

        final = self.generations_directory / validated.generation_id
        self.generations_directory.mkdir(parents=True, exist_ok=True)
        if final.exists():
            self._verify_promoted_package(final, validated)
        else:
            staging = self.root / "state" / "staging" / (
                f"full-publication-{validated.generation_id}-{uuid.uuid4().hex}"
            )
            staging.mkdir(parents=True)
            try:
                source_manifest, artifact_files, _manifest_sha = _load_manifest(validated.candidate_directory)
                for entry in artifact_files:
                    source = _safe_child(validated.candidate_directory, entry["path"])
                    target = _safe_child(staging, entry["path"])
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(source, target)
                    with target.open("r+b") as handle:
                        os.fsync(handle.fileno())
                self._bind_semantic_to_generation(staging, validated.generation_id)
                generation_manifest = {
                    **source_manifest,
                    "source_manifest_sha256": validated.manifest_sha256,
                    "runtime_content_generation_id": validated.generation_id,
                    "artifacts": self._checksummed_files(staging),
                }
                generation_manifest_path = staging / "generation_manifest.json"
                generation_manifest_path.write_text(
                    json.dumps(generation_manifest, indent=2) + "\n", encoding="utf-8"
                )
                with generation_manifest_path.open("r+b") as handle:
                    os.fsync(handle.fileno())
                output_files = self._checksummed_files(staging)
                publication_manifest = {
                    "format": "codeatlas-full-generation",
                    "format_version": 1,
                    "generation_id": validated.generation_id,
                    "source_manifest_sha256": validated.manifest_sha256,
                    "runtime_content_generation_id": validated.generation_id,
                    "artifacts": output_files,
                }
                manifest_path = staging / "publication_manifest.json"
                manifest_path.write_text(json.dumps(publication_manifest, indent=2) + "\n", encoding="utf-8")
                with manifest_path.open("r+b") as handle:
                    os.fsync(handle.fileno())
                self._verify_publication_manifest(staging, publication_manifest)
                _flush_tree_directories(staging)
                os.replace(staging, final)
                _flush_directory(final.parent)
            except BaseException:
                # An atomically promoted but unpublished directory is retained
                # for explicit recovery and never becomes visible by its name.
                if staging.exists() and not (final.exists() and staging == final):
                    shutil.rmtree(staging, ignore_errors=True)
                raise

        if after_promotion is not None:
            after_promotion(final)
        result = self._switch_active(validated, final, expected_active_generation_id)
        self.publisher._base_snapshots[validated.generation_id] = validated.base_snapshot
        self.store.base_generation_id = validated.generation_id
        self.store.base_root = final
        self.store._base_snapshot = validated.base_snapshot
        self.store._base_identity = validated.base_snapshot.base_identity
        self.store.marker_path = self._marker_path(validated.generation_id)
        return result

    def _bind_semantic_to_generation(self, directory: Path, generation_id: str) -> None:
        path = directory / "indexes" / "semantic" / "embedding_metadata.json"
        metadata = json.loads(path.read_text(encoding="utf-8"))
        metadata["corpus_generation_id"] = generation_id
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
        with temporary.open("r+b") as handle:
            os.fsync(handle.fileno())
        os.replace(temporary, path)

    @staticmethod
    def _checksummed_files(root: Path) -> list[dict]:
        result = []
        for path in sorted((item for item in root.rglob("*") if item.is_file()), key=lambda p: p.relative_to(root).as_posix()):
            if path.is_symlink():
                raise FullGenerationValidationError("published generation may not contain symlinks")
            result.append({
                "path": path.relative_to(root).as_posix(),
                "size_bytes": path.stat().st_size,
                "sha256": _sha256(path),
            })
        return result

    @staticmethod
    def _verify_publication_manifest(root: Path, manifest: dict) -> None:
        _manifest_files(root, manifest, manifest_filename="publication_manifest.json")

    def _verify_promoted_package(self, directory: Path, candidate: ValidatedFullGeneration) -> None:
        try:
            manifest = json.loads((directory / "publication_manifest.json").read_text(encoding="utf-8"))
            if (
                manifest.get("generation_id") != candidate.generation_id
                or manifest.get("source_manifest_sha256") != candidate.manifest_sha256
            ):
                raise FullGenerationValidationError("promoted directory belongs to a different candidate")
            self._verify_publication_manifest(directory, manifest)
        except (OSError, ValueError) as error:
            raise FullGenerationValidationError("promoted full-generation package is invalid") from error

    def _switch_active(self, candidate: ValidatedFullGeneration, final: Path, expected_active: str):
        from ..semantic.embedding_storage import load_embeddings
        from ..semantic.lsa_model import load_query_model

        semantic_dir = final / "indexes" / "semantic"
        semantic_index = load_embeddings(semantic_dir)
        semantic_model = load_query_model(semantic_dir, semantic_index.metadata, self.root / "models")
        semantic_metadata_path = semantic_dir / "embedding_metadata.json"
        semantic_metadata_sha = _sha256(semantic_metadata_path)
        semantic_digest = _directory_digest(semantic_dir)
        artifact_id = f"full-{candidate.generation_id}"
        now = _utc_now()
        final_relative = final.relative_to(self.root).as_posix()
        _write_marker(self._marker_path(candidate.generation_id), candidate.base_snapshot.base_identity)

        connection = self.store._transaction()
        try:
            active = connection.execute(
                "SELECT generation_id FROM active_generation WHERE singleton=1"
            ).fetchone()
            if active is None or active["generation_id"] != expected_active:
                raise PublicationError("active generation changed before full-generation publication")
            pending = connection.execute(
                "SELECT operation_id FROM operations WHERE state='pending' LIMIT 1"
            ).fetchone()
            if pending is not None:
                raise PublicationError("full-generation publication is blocked by a pending submission")
            if connection.execute(
                "SELECT 1 FROM generations WHERE generation_id=?", (candidate.generation_id,)
            ).fetchone():
                raise FullGenerationValidationError("generation ID is already registered")

            candidate_ids = set(candidate.base_snapshot.document_offsets)
            max_candidate_id = candidate.base_snapshot.maximum_document_id
            reservations = connection.execute("SELECT doc_id,operation_id FROM document_reservations").fetchall()
            published_ids = {
                int(row["doc_id"])
                for row in connection.execute(
                    "SELECT doc_id FROM operations WHERE state='published' AND doc_id IS NOT NULL"
                )
            }
            collisions = [
                int(row["doc_id"])
                for row in reservations
                if (
                    int(row["doc_id"]) <= max_candidate_id
                    and int(row["doc_id"]) not in candidate_ids
                ) or (
                    int(row["doc_id"]) in candidate_ids
                    and int(row["doc_id"]) not in published_ids
                )
            ]
            if collisions:
                raise PublicationError(f"candidate collides with reserved document IDs: {collisions[:5]}")

            connection.execute(
                "INSERT INTO generations(generation_id,parent_generation_id,status,artifact_path,staging_path,manifest_sha256,operation_id,created_at) "
                "VALUES(?,NULL,'base',?,NULL,?,NULL,?)",
                (candidate.generation_id, final_relative,
                 _sha256(final / "publication_manifest.json"), now),
            )
            connection.execute(
                "CREATE TABLE IF NOT EXISTS corpus_generation_history ("
                "generation_id TEXT PRIMARY KEY, previous_generation_id TEXT NOT NULL,"
                "previous_semantic_artifact_id TEXT, published_at TEXT NOT NULL, rolled_back_at TEXT)"
            )
            connection.execute(
                "INSERT INTO corpus_generation_history(generation_id,previous_generation_id,previous_semantic_artifact_id,published_at) "
                "VALUES(?,?,?,?)",
                (candidate.generation_id, expected_active,
                 (connection.execute("SELECT artifact_id FROM active_semantic_reference WHERE singleton=1").fetchone() or [None])[0], now),
            )
            connection.execute(
                "UPDATE state_meta SET value=? WHERE key='root_identity'",
                (candidate.base_snapshot.root_identity,),
            )
            for key, value in (
                ("corpus_sha256", candidate.base_snapshot.corpus_sha256),
                ("lexicon_sha256", candidate.base_snapshot.lexicon_sha256),
                ("base_identity", candidate.base_snapshot.base_identity),
                ("document_count", str(candidate.base_snapshot.document_count)),
                ("maximum_document_id", str(candidate.base_snapshot.maximum_document_id)),
            ):
                connection.execute("UPDATE state_meta SET value=? WHERE key=?", (value, key))

            old_doc_high = int(connection.execute("SELECT value FROM counters WHERE name='document_id'").fetchone()[0])
            old_term_high = int(connection.execute("SELECT value FROM counters WHERE name='term_id'").fetchone()[0])
            max_term = max(candidate.base_snapshot.lexicon.id_to_term, default=0)
            connection.execute(
                "UPDATE counters SET value=? WHERE name='document_id'",
                (max(old_doc_high, candidate.base_snapshot.maximum_document_id),),
            )
            connection.execute(
                "UPDATE counters SET value=? WHERE name='term_id'", (max(old_term_high, max_term),)
            )
            connection.execute("DELETE FROM term_allocations")
            connection.executemany(
                "INSERT INTO term_allocations(term_id,term,origin,created_at) VALUES(?,?,'base',?)",
                ((term_id, term, now) for term_id, term in sorted(candidate.base_snapshot.lexicon.id_to_term.items())),
            )

            connection.execute("DELETE FROM content_fingerprints")
            operation_for_doc = {
                int(row["doc_id"]): row["operation_id"]
                for row in connection.execute(
                    "SELECT operation_id,doc_id FROM operations WHERE state='published' AND doc_id IS NOT NULL"
                )
            }
            fingerprint_rows = []
            for doc_id, fingerprint in candidate.base_snapshot.base_fingerprints:
                operation_id = operation_for_doc.get(doc_id)
                fingerprint_rows.append((
                    fingerprint, doc_id, operation_id,
                    "published" if operation_id else "base",
                ))
            connection.executemany(
                "INSERT OR IGNORE INTO content_fingerprints(fingerprint,doc_id,operation_id,state) VALUES(?,?,?,?)",
                fingerprint_rows,
            )
            connection.executemany(
                "DELETE FROM document_reservations WHERE doc_id=?",
                ((doc_id,) for doc_id in sorted(candidate_ids.intersection(published_ids))),
            )

            connection.execute(
                "UPDATE generations SET status='retired',retired_at=? WHERE generation_id=? AND status='published'",
                (now, expected_active),
            )
            connection.execute(
                "UPDATE active_generation SET generation_id=?,updated_at=? WHERE singleton=1",
                (candidate.generation_id, now),
            )
            connection.execute(
                "INSERT INTO semantic_artifacts(artifact_id,model_name,model_version,dimension,source_generation_id,artifact_path,staging_path,metadata_sha256,artifact_sha256,publication_status,created_at,published_at) "
                "VALUES(?,?,?,?,?,?,NULL,?,?,'published',?,?)",
                (artifact_id, semantic_model.name, semantic_model.version,
                 semantic_model.dimension, candidate.generation_id,
                 (Path(final_relative) / "indexes" / "semantic").as_posix(),
                 semantic_metadata_sha, semantic_digest, now, now),
            )
            connection.execute(
                "INSERT INTO active_semantic_reference(singleton,artifact_id,updated_at) VALUES(1,?,?) "
                "ON CONFLICT(singleton) DO UPDATE SET artifact_id=excluded.artifact_id,updated_at=excluded.updated_at",
                (artifact_id, now),
            )
            connection.execute("UPDATE semantic_state SET initialized=1 WHERE singleton=1")
            connection.execute("COMMIT")
        except BaseException:
            if connection.in_transaction:
                self.store._rollback_close(connection)
            raise
        else:
            connection.close()
        return self.publisher.load_generation(candidate.generation_id)

    def rollback(self, generation_id: str, *, expected_active_generation_id: str):
        """Atomically restore the generation that preceded a full publication."""
        from ..dynamic_state import _fingerprint_base_document, _load_base_snapshot

        connection = self.store._connect()
        try:
            active = connection.execute("SELECT generation_id FROM active_generation WHERE singleton=1").fetchone()
            history = connection.execute(
                "SELECT previous_generation_id,previous_semantic_artifact_id FROM corpus_generation_history WHERE generation_id=?",
                (generation_id,),
            ).fetchone()
        finally:
            connection.close()
        if active is None or active["generation_id"] != expected_active_generation_id or expected_active_generation_id != generation_id:
            raise PublicationError("rollback requires the full generation to remain the active generation")
        if history is None:
            raise PublicationError("no rollback target is recorded for this full generation")
        target_id = history["previous_generation_id"]
        target = self.publisher.load_generation(target_id)
        base_snapshot = self.publisher._base_snapshots.get(
            _base_generation_id(target),
            _load_base_snapshot(target.base_root, identity_root=self.root),
        )
        semantic_id = history["previous_semantic_artifact_id"]
        now = _utc_now()
        marker_id = _base_generation_id(target)
        _write_marker(self._marker_path(marker_id), base_snapshot.base_identity)
        connection = self.store._transaction()
        try:
            active_now = connection.execute("SELECT generation_id FROM active_generation WHERE singleton=1").fetchone()
            pending = connection.execute("SELECT 1 FROM operations WHERE state='pending' LIMIT 1").fetchone()
            if active_now is None or active_now[0] != expected_active_generation_id or pending:
                raise PublicationError("active generation changed or a submission is pending")
            _rewrite_allocator_binding(connection, target, base_snapshot, now)
            connection.execute("UPDATE active_generation SET generation_id=?,updated_at=? WHERE singleton=1", (target_id, now))
            if semantic_id is None:
                connection.execute("DELETE FROM active_semantic_reference WHERE singleton=1")
                connection.execute("UPDATE semantic_state SET initialized=0 WHERE singleton=1")
            else:
                connection.execute("UPDATE active_semantic_reference SET artifact_id=?,updated_at=? WHERE singleton=1", (semantic_id, now))
            connection.execute("UPDATE corpus_generation_history SET rolled_back_at=? WHERE generation_id=?", (now, generation_id))
            connection.execute("COMMIT")
        except BaseException:
            if connection.in_transaction:
                self.store._rollback_close(connection)
            raise
        else:
            connection.close()
        self.store.base_generation_id = marker_id
        self.store.base_root = target.base_root
        self.store._base_snapshot = base_snapshot
        self.store._base_identity = base_snapshot.base_identity
        self.store.marker_path = self._marker_path(marker_id)
        return target

    def recover(self) -> dict[str, tuple[str, ...]]:
        """Classify promoted full packages; never changes active state implicitly."""
        active_id = self.publisher.active_generation_id()
        connection = self.store._connect()
        try:
            rows = connection.execute(
                "SELECT generation_id,status,artifact_path FROM generations "
                "WHERE parent_generation_id IS NULL AND artifact_path LIKE 'indexes/corpus-generations/%'"
            ).fetchall()
        finally:
            connection.close()
        published, invalid, orphaned = [], [], []
        registered_paths = set()
        for row in rows:
            directory = (self.root / row["artifact_path"]).resolve()
            registered_paths.add(directory)
            try:
                manifest = json.loads((directory / "publication_manifest.json").read_text(encoding="utf-8"))
                self._verify_publication_manifest(directory, manifest)
                if manifest.get("generation_id") != row["generation_id"]:
                    raise FullGenerationValidationError("package ID differs from SQLite record")
                if row["generation_id"] == active_id:
                    published.append(row["generation_id"])
            except Exception:
                invalid.append(row["generation_id"])
        if self.generations_directory.is_dir():
            for directory in self.generations_directory.iterdir():
                if directory.is_dir() and directory not in registered_paths and (directory / "publication_manifest.json").is_file():
                    try:
                        manifest = json.loads((directory / "publication_manifest.json").read_text(encoding="utf-8"))
                        self._verify_publication_manifest(directory, manifest)
                        orphaned.append(manifest["generation_id"])
                    except Exception:
                        invalid.append(directory.name)
        return {
            "active": (active_id,),
            "published": tuple(sorted(published)),
            "orphaned_valid": tuple(sorted(orphaned)),
            "invalid": tuple(sorted(invalid)),
        }

    def _marker_path(self, generation_id: str) -> Path:
        from ..dynamic_state import INITIALIZED_MARKER

        name = INITIALIZED_MARKER if generation_id == "base" else f".dynamic-content.{generation_id}.initialized"
        return self.root / name


def _base_generation_id(snapshot) -> str:
    current = snapshot
    while current.parent_generation is not None:
        current = current.parent_generation
    return current.generation_id


def _write_marker(path: Path, identity: str) -> None:
    temporary = path.with_name(path.name + f".{uuid.uuid4().hex}.tmp")
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with temporary.open("w", encoding="ascii", newline="\n") as handle:
            handle.write(identity + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def _rewrite_allocator_binding(connection, snapshot, base_snapshot, now: str) -> None:
    """Rebuild base-derived allocator maps while preserving ID high-water marks."""
    from ..dynamic_state import _fingerprint_base_document

    connection.execute("UPDATE state_meta SET value=? WHERE key='root_identity'", (base_snapshot.root_identity,))
    for key, value in (
        ("corpus_sha256", base_snapshot.corpus_sha256),
        ("lexicon_sha256", base_snapshot.lexicon_sha256),
        ("base_identity", base_snapshot.base_identity),
        ("document_count", str(base_snapshot.document_count)),
        ("maximum_document_id", str(base_snapshot.maximum_document_id)),
    ):
        connection.execute("UPDATE state_meta SET value=? WHERE key=?", (value, key))
    doc_high = int(connection.execute("SELECT value FROM counters WHERE name='document_id'").fetchone()[0])
    term_high = int(connection.execute("SELECT value FROM counters WHERE name='term_id'").fetchone()[0])
    all_ids = snapshot.document_store.doc_ids()
    combined_terms = dict(snapshot.base_lexicon.id_to_term)
    current = snapshot
    delta_maps = []
    while current is not None:
        delta_maps.append(current.delta_lexicon.id_to_term)
        current = current.parent_generation
    for terms in reversed(delta_maps):
        combined_terms.update(terms)
    maximum_base_term = max(snapshot.base_lexicon.id_to_term, default=0)
    connection.execute("UPDATE counters SET value=? WHERE name='document_id'", (max(doc_high, max(all_ids, default=0)),))
    connection.execute("UPDATE counters SET value=? WHERE name='term_id'", (max(term_high, max(combined_terms, default=0)),))
    connection.execute("DELETE FROM term_allocations")
    connection.executemany(
        "INSERT INTO term_allocations(term_id,term,origin,created_at) VALUES(?,?,?,?)",
        ((term_id, term, "base" if term_id <= maximum_base_term else "dynamic", now)
         for term_id, term in sorted(combined_terms.items())),
    )
    operation_for_doc = {
        int(row["doc_id"]): row["operation_id"]
        for row in connection.execute(
            "SELECT operation_id,doc_id FROM operations WHERE state='published' AND doc_id IS NOT NULL"
        )
    }
    connection.execute("DELETE FROM content_fingerprints")
    fingerprints = {}
    for _doc_id, document in snapshot.document_store.iter_documents():
        fingerprint = _fingerprint_base_document(document)
        existing = fingerprints.get(fingerprint)
        if existing is None or document["doc_id"] < existing[0]:
            operation_id = operation_for_doc.get(document["doc_id"])
            fingerprints[fingerprint] = (
                document["doc_id"], operation_id,
                "published" if operation_id else "base",
            )
    connection.executemany(
        "INSERT INTO content_fingerprints(fingerprint,doc_id,operation_id,state) VALUES(?,?,?,?)",
        ((fingerprint, doc_id, operation_id, state)
         for fingerprint, (doc_id, operation_id, state) in fingerprints.items()),
    )
