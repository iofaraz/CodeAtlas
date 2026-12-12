"""Build, validate, and optionally publish a full-corpus LSA refresh."""
from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from search_engine.dynamic_state import DynamicStateStore  # noqa: E402
from search_engine.indexing.generation_publication import GenerationPublisher  # noqa: E402
from search_engine.semantic.refresh import build_lsa_refresh  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=None, help="CodeAtlas data root (defaults to CODEATLAS_ROOT)")
    parser.add_argument("--output", type=Path, default=None, help="new staging output directory")
    parser.add_argument("--dimension", type=int, default=200)
    parser.add_argument("--min-df", type=int, default=2)
    parser.add_argument("--max-terms", type=int, default=50_000)
    parser.add_argument(
        "--publish", action="store_true",
        help="atomically activate the validated artifacts through SQLite",
    )
    parser.add_argument(
        "--recover", action="store_true",
        help="validate and resume semantic publications interrupted after staging",
    )
    args = parser.parse_args()
    if args.publish and args.recover:
        parser.error("--publish and --recover cannot be combined")
    root = args.root or Path(os.environ.get("CODEATLAS_ROOT", ROOT))
    root = root.expanduser().resolve()
    output = args.output or (
        root / "state" / "semantic-refresh" / f"lsa-{uuid.uuid4().hex}"
    )
    publisher = GenerationPublisher(DynamicStateStore(root))
    if args.recover:
        recovery = publisher.recover_semantic_artifacts()
        resumed = []
        for artifact_id in recovery["validated_unpublished"]:
            resumed.append(publisher.resume_semantic_publication(artifact_id).__dict__)
        print(json.dumps({"recovery": recovery, "resumed": resumed}, indent=2))
        return
    manifest = build_lsa_refresh(
        publisher,
        output,
        dimension=args.dimension,
        min_df=args.min_df,
        max_terms=args.max_terms,
    )
    result = {"output": str(output.resolve()), **manifest}
    if args.publish:
        result["semantic_reference"] = publisher.publish_semantic_refresh(output).__dict__
    print(json.dumps(result, indent=2))
    if not args.publish:
        print("Artifacts are validated in staging; active semantic search artifacts were not changed.")


if __name__ == "__main__":
    main()
