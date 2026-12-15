"""Build and validate a full-corpus LSA refresh without publishing it."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import uuid
from pathlib import Path

import numpy as np

from ..indexing.generation_publication import GenerationPublisher
from .document_embeddings import (
    TEXT_PREPARATION,
    build_document_embeddings,
    prepare_document_text,
)
from .embedding_storage import (
    EMBEDDINGS_FILE,
    FORMAT_VERSION,
    METADATA_FILE,
    load_embeddings,
)
from .lsa_model import LSA_FILE, LsaModel
from .similarity import unit_vector


class SemanticRefreshError(RuntimeError):
    """A staged semantic refresh is incomplete or incompatible."""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _atomic_json(path: Path, value: dict) -> None:
    temporary = path.with_name(path.name + ".tmp")
    try:
        with temporary.open("w", encoding="utf-8", newline="\n") as target:
            json.dump(value, target, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            target.write("\n")
            target.flush()
            os.fsync(target.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def build_lsa_refresh(
    publisher: GenerationPublisher,
    output_directory: str | os.PathLike[str],
    *,
    dimension: int = 200,
    min_df: int = 2,
    max_terms: int = 50_000,
) -> dict:
    """Build a complete staged LSA set from one leased active corpus snapshot.

    The returned artifact is deliberately not registered or made visible to
    search. Pass it separately to the publisher's transactional semantic
    publication method after validation.
    """
    if not isinstance(publisher, GenerationPublisher):
        raise TypeError("publisher must be a GenerationPublisher")
    output = Path(output_directory).expanduser().resolve()
    if output.exists():
        raise FileExistsError(f"semantic refresh output already exists: {output}")
    root = publisher.store.data_root
    if output == root / "indexes" / "semantic" or (root / "indexes" / "semantic") in output.parents:
        raise SemanticRefreshError("refresh output cannot replace active semantic artifacts")
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(f".{output.name}.building-{uuid.uuid4().hex}")
    temporary.mkdir()
    try:
        semantic_directory = temporary / "semantic"
        semantic_directory.mkdir()
        corpus_path = temporary / "published-corpus.jsonl"
        with publisher.capture_snapshot() as snapshot:
            documents = [document for _doc_id, document in snapshot.document_store.iter_documents()]
            expected_ids = [document["doc_id"] for document in documents]
            if not documents or len(expected_ids) != len(set(expected_ids)):
                raise SemanticRefreshError("published corpus is empty or contains duplicate document IDs")
            with corpus_path.open("w", encoding="utf-8", newline="\n") as target:
                for document in documents:
                    target.write(json.dumps(document, ensure_ascii=False, separators=(",", ":")) + "\n")
                target.flush()
                os.fsync(target.fileno())

            model = LsaModel.fit(
                corpus_path, dimension=dimension, min_df=min_df, max_terms=max_terms
            )
            model.save(semantic_directory)
            embedding_count = build_document_embeddings(
                corpus_path,
                semantic_directory,
                model,
                corpus_generation_id=snapshot.generation_id,
            )
            loaded_model = LsaModel.load(semantic_directory)
            index = load_embeddings(semantic_directory)
            if (
                loaded_model.name != index.metadata["model_name"]
                or loaded_model.version != index.metadata["model_version"]
                or loaded_model.dimension != index.metadata["dimension"]
            ):
                raise SemanticRefreshError("LSA model and embedding metadata are incompatible")
            expected_embedding_ids = {
                document["doc_id"]
                for document in documents
                if prepare_document_text(document)
            }
            found_embedding_ids = set(int(doc_id) for doc_id in index.doc_ids)
            if found_embedding_ids != expected_embedding_ids or embedding_count != len(expected_embedding_ids):
                raise SemanticRefreshError("embedding rows do not cover the complete prepared corpus")
            valid_vector_ids = [
                int(doc_id)
                for doc_id, vector in zip(index.doc_ids, index.matrix)
                if bool(vector.any())
            ]
            _atomic_json(
                semantic_directory / "semantic_coverage.json",
                {
                    "format": "codeatlas-semantic-coverage",
                    "version": 1,
                    "corpus_generation_id": snapshot.generation_id,
                    "model_name": loaded_model.name,
                    "model_version": loaded_model.version,
                    "dimension": loaded_model.dimension,
                    "source_document_ids": sorted(expected_ids),
                    "embedding_document_ids": sorted(found_embedding_ids),
                    "excluded_document_ids": sorted(set(expected_ids) - expected_embedding_ids),
                    "valid_vector_document_ids": sorted(valid_vector_ids),
                    "pending_document_ids": sorted(set(expected_ids) - set(valid_vector_ids)),
                },
            )
            corpus_generation_id = snapshot.generation_id
        if publisher.active_generation_id() != corpus_generation_id:
            raise SemanticRefreshError(
                "active content generation advanced during the LSA build; discard and rebuild"
            )
        corpus_path.unlink()

        artifacts = {}
        for path in sorted(semantic_directory.iterdir(), key=lambda item: item.name):
            if path.is_file():
                artifacts[path.name] = {"size": path.stat().st_size, "sha256": _sha256(path)}
        manifest = {
            "format": "codeatlas-lsa-refresh",
            "version": 1,
            "publication_status": "pending",
            "corpus_generation_id": corpus_generation_id,
            "model_name": loaded_model.name,
            "model_version": loaded_model.version,
            "dimension": loaded_model.dimension,
            "source_document_count": len(expected_ids),
            "embedding_count": embedding_count,
            "artifacts": artifacts,
        }
        _atomic_json(temporary / "semantic-refresh.json", manifest)
        os.replace(temporary, output)
        return manifest
    except BaseException:
        shutil.rmtree(temporary, ignore_errors=True)
        raise


def resolve_active_semantic_directory(publisher: GenerationPublisher) -> Path | None:
    """Return the active semantic artifact directory if configured, else None."""
    reference = publisher.active_semantic_reference()
    root = publisher.store.data_root
    if reference is not None:
        base_directory = (root / reference.artifact_path).resolve()
        if root not in base_directory.parents and base_directory != root:
            raise SemanticRefreshError("active semantic artifact path escapes data root")
        nested = base_directory / "semantic"
        return nested if nested.is_dir() else base_directory
    base_semantic = root / "indexes" / "semantic"
    if (base_semantic / METADATA_FILE).is_file():
        return base_semantic
    return None


def build_incremental_lsa_update(
    publisher: GenerationPublisher,
    output_directory: str | os.PathLike[str],
) -> dict | None:
    """Extend the active LSA embeddings for newly published documents without refitting."""
    if not isinstance(publisher, GenerationPublisher):
        raise TypeError("publisher must be a GenerationPublisher")
    semantic_source = resolve_active_semantic_directory(publisher)
    if semantic_source is None:
        return None
    output = Path(output_directory).expanduser().resolve()
    if output.exists():
        raise FileExistsError(f"semantic refresh output already exists: {output}")
    root = publisher.store.data_root
    if output == root / "indexes" / "semantic" or (root / "indexes" / "semantic") in output.parents:
        raise SemanticRefreshError("refresh output cannot replace active semantic artifacts")
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(f".{output.name}.building-{uuid.uuid4().hex}")
    temporary.mkdir()
    try:
        semantic_directory = temporary / "semantic"
        semantic_directory.mkdir()
        model = LsaModel.load(semantic_source)
        existing_index = load_embeddings(semantic_source)
        if (
            model.name != existing_index.metadata["model_name"]
            or model.version != existing_index.metadata["model_version"]
            or model.dimension != existing_index.metadata["dimension"]
        ):
            raise SemanticRefreshError("active LSA model and embedding metadata are incompatible")

        with publisher.capture_snapshot() as snapshot:
            corpus_generation_id = snapshot.generation_id
            source_ids = sorted(int(doc_id) for doc_id in snapshot.document_store.doc_ids())
            if not source_ids:
                raise SemanticRefreshError("published corpus is empty")
            existing_ids = {int(doc_id) for doc_id in existing_index.doc_ids}
            missing_ids = [doc_id for doc_id in source_ids if doc_id not in existing_ids]
            missing_docs = snapshot.document_store.get_many(missing_ids) if missing_ids else {}

        if publisher.active_generation_id() != corpus_generation_id:
            raise SemanticRefreshError(
                "active content generation advanced during incremental LSA update; discard and rebuild"
            )

        new_records: list[tuple[int, np.ndarray]] = []
        excluded_new_ids: set[int] = set()
        for doc_id in missing_ids:
            document = missing_docs.get(doc_id)
            if document is None:
                raise SemanticRefreshError(f"published document {doc_id} missing from document store")
            text = prepare_document_text(document)
            if not text:
                excluded_new_ids.add(doc_id)
                continue
            vector = np.asarray(model.embed_documents([text])[0], dtype=np.float32)
            unit_vector(vector, model.dimension)
            new_records.append((doc_id, vector))

        shutil.copy2(semantic_source / LSA_FILE, semantic_directory / LSA_FILE)

        source_set = set(source_ids)
        digest = hashlib.sha256()
        written_count = 0
        embeddings_target = semantic_directory / EMBEDDINGS_FILE
        with (
            (semantic_source / EMBEDDINGS_FILE).open("rb") as source_handle,
            embeddings_target.open("wb") as target_handle,
        ):
            for raw_line in source_handle:
                if not raw_line.strip():
                    continue
                digest.update(raw_line)
                target_handle.write(raw_line)
                written_count += 1
            for doc_id, vector in new_records:
                line = (json.dumps({"doc_id": doc_id, "vector": vector.tolist()}) + "\n").encode("utf-8")
                digest.update(line)
                target_handle.write(line)
                written_count += 1

        embedding_metadata = {
            "text_preparation": existing_index.metadata.get("text_preparation", TEXT_PREPARATION),
            "corpus_generation_id": corpus_generation_id,
            "format_version": FORMAT_VERSION,
            "model_name": model.name,
            "model_version": model.version,
            "dimension": model.dimension,
            "count": written_count,
            "sha256": digest.hexdigest(),
        }
        _atomic_json(semantic_directory / METADATA_FILE, embedding_metadata)

        valid_ids = {
            int(doc_id)
            for doc_id, vector in zip(existing_index.doc_ids, existing_index.matrix)
            if bool(vector.any())
        }
        for doc_id, vector in new_records:
            if bool(vector.any()):
                valid_ids.add(doc_id)
        embedding_ids = existing_ids | {doc_id for doc_id, _ in new_records}
        excluded_ids = sorted(source_set - embedding_ids)
        _atomic_json(
            semantic_directory / "semantic_coverage.json",
            {
                "format": "codeatlas-semantic-coverage",
                "version": 1,
                "corpus_generation_id": corpus_generation_id,
                "model_name": model.name,
                "model_version": model.version,
                "dimension": model.dimension,
                "source_document_ids": source_ids,
                "embedding_document_ids": sorted(embedding_ids),
                "excluded_document_ids": excluded_ids,
                "valid_vector_document_ids": sorted(valid_ids & source_set),
                "pending_document_ids": sorted(source_set - (valid_ids & source_set)),
            },
        )

        artifacts = {}
        for path in sorted(semantic_directory.iterdir(), key=lambda item: item.name):
            if path.is_file():
                artifacts[path.name] = {"size": path.stat().st_size, "sha256": _sha256(path)}
        manifest = {
            "format": "codeatlas-lsa-refresh",
            "version": 1,
            "publication_status": "pending",
            "corpus_generation_id": corpus_generation_id,
            "model_name": model.name,
            "model_version": model.version,
            "dimension": model.dimension,
            "source_document_count": len(source_ids),
            "embedding_count": written_count,
            "artifacts": artifacts,
        }
        _atomic_json(temporary / "semantic-refresh.json", manifest)
        os.replace(temporary, output)
        return manifest
    except BaseException:
        shutil.rmtree(temporary, ignore_errors=True)
        raise


def validate_lsa_refresh(directory: str | os.PathLike[str]) -> tuple[dict, LsaModel, object, dict]:
    """Revalidate staged/published LSA files and their declared ID coverage."""
    directory = Path(directory)
    try:
        manifest = json.loads((directory / "semantic-refresh.json").read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise SemanticRefreshError(f"semantic refresh manifest is missing or invalid: {error}") from error
    required = {
        "format", "version", "publication_status", "corpus_generation_id",
        "model_name", "model_version", "dimension", "source_document_count",
        "embedding_count", "artifacts",
    }
    if not isinstance(manifest, dict) or set(manifest) != required:
        raise SemanticRefreshError("semantic refresh manifest has invalid fields")
    if manifest["format"] != "codeatlas-lsa-refresh" or manifest["version"] != 1:
        raise SemanticRefreshError("unsupported semantic refresh manifest")
    if (
        any(not isinstance(manifest[key], str) or not manifest[key] for key in (
            "corpus_generation_id", "model_name", "model_version"
        ))
        or isinstance(manifest["dimension"], bool)
        or not isinstance(manifest["dimension"], int)
        or manifest["dimension"] < 1
        or isinstance(manifest["source_document_count"], bool)
        or not isinstance(manifest["source_document_count"], int)
        or manifest["source_document_count"] < 1
        or isinstance(manifest["embedding_count"], bool)
        or not isinstance(manifest["embedding_count"], int)
        or manifest["embedding_count"] < 0
    ):
        raise SemanticRefreshError("semantic refresh manifest contains invalid identities or dimensions")
    if manifest["publication_status"] != "pending":
        raise SemanticRefreshError("only pending semantic refresh artifacts may be published")
    if not isinstance(manifest["corpus_generation_id"], str) or not manifest["corpus_generation_id"]:
        raise SemanticRefreshError("semantic refresh has no source content generation")
    if not isinstance(manifest["artifacts"], dict) or not manifest["artifacts"]:
        raise SemanticRefreshError("semantic refresh artifact list is invalid")
    semantic_directory = directory / "semantic"
    actual = {path.name for path in semantic_directory.iterdir() if path.is_file()}
    if actual != set(manifest["artifacts"]):
        raise SemanticRefreshError("semantic artifact files differ from the manifest")
    for name, record in manifest["artifacts"].items():
        if (
            Path(name).name != name or not isinstance(record, dict)
            or set(record) != {"size", "sha256"}
            or isinstance(record.get("size"), bool)
            or not isinstance(record.get("size"), int) or record["size"] < 0
            or not isinstance(record.get("sha256"), str)
            or len(record["sha256"]) != 64
            or any(char not in "0123456789abcdef" for char in record["sha256"])
        ):
            raise SemanticRefreshError("semantic artifact manifest entry is malformed")
        path = semantic_directory / name
        if path.stat().st_size != record["size"] or _sha256(path) != record["sha256"]:
            raise SemanticRefreshError(f"semantic artifact is missing or corrupt: {name}")
    try:
        model = LsaModel.load(semantic_directory)
        index = load_embeddings(semantic_directory)
        coverage = json.loads((semantic_directory / "semantic_coverage.json").read_text(encoding="utf-8"))
    except Exception as error:
        raise SemanticRefreshError(f"semantic artifact validation failed: {error}") from error
    index_dimension = index.metadata.get("dimension")
    if isinstance(index_dimension, bool) or not isinstance(index_dimension, int):
        raise SemanticRefreshError("embedding metadata dimension is invalid")
    if (
        model.name != manifest["model_name"]
        or model.version != manifest["model_version"]
        or model.dimension != manifest["dimension"]
        or index.metadata.get("corpus_generation_id") != manifest["corpus_generation_id"]
        or index.metadata.get("model_name") != model.name
        or index.metadata.get("model_version") != model.version
        or index.metadata.get("dimension") != model.dimension
        or len(index) != manifest["embedding_count"]
    ):
        raise SemanticRefreshError("semantic model, embedding metadata, and manifest disagree")
    if (
        not isinstance(coverage, dict)
        or set(coverage) != {
            "format", "version", "corpus_generation_id", "model_name", "model_version",
            "dimension", "source_document_ids", "embedding_document_ids",
            "excluded_document_ids", "valid_vector_document_ids", "pending_document_ids",
        }
        or coverage.get("format") != "codeatlas-semantic-coverage"
        or coverage.get("version") != 1
    ):
        raise SemanticRefreshError("semantic coverage metadata is malformed")
    if (
        isinstance(coverage.get("version"), bool)
        or not isinstance(coverage.get("version"), int)
        or isinstance(coverage.get("dimension"), bool)
        or not isinstance(coverage.get("dimension"), int)
    ):
        raise SemanticRefreshError("semantic coverage version or dimension is invalid")
    if (
        coverage.get("corpus_generation_id") != manifest["corpus_generation_id"]
        or coverage.get("model_name") != model.name
        or coverage.get("model_version") != model.version
        or coverage.get("dimension") != model.dimension
        or len(coverage.get("source_document_ids", [])) != manifest["source_document_count"]
    ):
        raise SemanticRefreshError("semantic coverage is incompatible with its manifest")
    source_ids = coverage["source_document_ids"]
    embedding_ids = coverage.get("embedding_document_ids")
    excluded_ids = coverage.get("excluded_document_ids")
    valid_ids = coverage.get("valid_vector_document_ids")
    pending_ids = coverage.get("pending_document_ids")
    id_lists = (source_ids, embedding_ids, excluded_ids, valid_ids, pending_ids)
    if any(not isinstance(values, list) or any(isinstance(v, bool) or not isinstance(v, int) or v <= 0 for v in values) for values in id_lists):
        raise SemanticRefreshError("semantic coverage contains invalid document IDs")
    if any(values != sorted(set(values)) for values in id_lists):
        raise SemanticRefreshError("semantic coverage document IDs must be unique and sorted")
    if set(embedding_ids) != set(int(doc_id) for doc_id in index.doc_ids):
        raise SemanticRefreshError("coverage embedding IDs do not match the embedding index")
    if set(embedding_ids).intersection(excluded_ids) or set(embedding_ids).union(excluded_ids) != set(source_ids):
        raise SemanticRefreshError("semantic coverage does not account for the full source corpus")
    actual_valid = {
        int(doc_id) for doc_id, vector in zip(index.doc_ids, index.matrix) if bool(vector.any())
    }
    if set(valid_ids) != actual_valid or set(pending_ids) != set(source_ids) - actual_valid:
        raise SemanticRefreshError("semantic valid-vector coverage is inconsistent")
    return manifest, model, index, coverage
