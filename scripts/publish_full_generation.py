"""Validate, atomically publish, inspect, or roll back a full CodeAtlas corpus."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "backend"))

from backend.search_engine.dynamic_state import DynamicStateStore  # noqa: E402
from backend.search_engine.indexing.full_generation import FullCorpusPublisher  # noqa: E402
from backend.search_engine.indexing.generation_publication import GenerationPublisher  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT, help="stable CodeAtlas data root")
    parser.add_argument("--candidate", type=Path, help="staged candidate directory")
    parser.add_argument("--expected-active", help="active generation ID observed before publication")
    parser.add_argument("--publish", action="store_true", help="perform the SQLite pointer switch")
    parser.add_argument("--rollback", metavar="GENERATION_ID", help="roll back the active full generation")
    parser.add_argument("--recover", action="store_true", help="inspect promoted/unpublished full generations")
    args = parser.parse_args()
    if sum((bool(args.candidate), bool(args.rollback), bool(args.recover))) != 1:
        parser.error("provide exactly one of --candidate, --rollback, or --recover")
    if args.publish and not args.candidate:
        parser.error("--publish requires --candidate")

    root = args.root.expanduser().resolve()
    publisher = GenerationPublisher(DynamicStateStore(root))
    full = FullCorpusPublisher(publisher)
    if args.recover:
        result = full.recover()
    elif args.rollback:
        expected = args.expected_active or publisher.active_generation_id()
        result = {"active_generation": full.rollback(
            args.rollback, expected_active_generation_id=expected
        ).generation_id}
    else:
        validated = full.validate(args.candidate)
        result = {
            "generation_id": validated.generation_id,
            "candidate": str(validated.candidate_directory),
            "documents": validated.base_snapshot.document_count,
            "validated": True,
            "publishable": True,
            "activated": False,
        }
        if args.publish:
            expected = args.expected_active or publisher.active_generation_id()
            active = publisher.publish_full_generation(
                validated.candidate_directory,
                expected_active_generation_id=expected,
            )
            result["active_generation"] = active.generation_id
            result["activated"] = True
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
