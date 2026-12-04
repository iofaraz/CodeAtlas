"""Build term-ID range-partitioned barrels from the Inverted Index.

Run from the repository root:

    python scripts/build_barrels.py --barrel-capacity 1000

Paths supplied to ``--inverted-index`` or ``--output-directory`` may be
absolute or relative to ``--root``. A relative ``--root`` is resolved from
the current working directory.
"""

from __future__ import annotations

import argparse
import sys
import time
from collections.abc import Sequence
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from backend.search_engine.indexing.barrels import (  # noqa: E402
    DEFAULT_METADATA_FILENAME,
    BarrelError,
    BarrelGenerator,
    BarrelMetadata,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--root",
        type=Path,
        default=REPO_ROOT,
        help="repository root (default: detected repository root)",
    )
    parser.add_argument(
        "--inverted-index",
        type=Path,
        default=None,
        help=(
            "source Inverted Index; relative paths are resolved against --root "
            "(default: <root>/indexes/inverted/inverted_index.jsonl)"
        ),
    )
    parser.add_argument(
        "--output-directory",
        type=Path,
        default=None,
        help=(
            "barrel output directory; relative paths are resolved against --root "
            "(default: <root>/indexes/barrels)"
        ),
    )
    parser.add_argument(
        "--barrel-capacity",
        type=int,
        required=True,
        help="number of term IDs assigned to each barrel",
    )
    return parser


def _resolve_path(root: Path, supplied: Path | None, default_relative: Path) -> Path:
    path = supplied if supplied is not None else default_relative
    if not path.is_absolute():
        path = root / path
    return path.resolve()


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.barrel_capacity <= 0:
        parser.error("--barrel-capacity must be a positive integer")

    root = args.root.resolve()
    source_path = _resolve_path(
        root,
        args.inverted_index,
        Path("indexes") / "inverted" / "inverted_index.jsonl",
    )
    output_directory = _resolve_path(
        root,
        args.output_directory,
        Path("indexes") / "barrels",
    )
    if not source_path.is_file():
        print(
            f"Barrel build failed: Inverted Index file not found at {source_path}",
            file=sys.stderr,
        )
        return 1

    started = time.perf_counter()
    try:
        generator = BarrelGenerator(
            source_path,
            output_directory,
            args.barrel_capacity,
        )
        generator.generate()
        metadata_path = output_directory / DEFAULT_METADATA_FILENAME
        metadata = BarrelMetadata.load(metadata_path)
    except KeyboardInterrupt:
        print("Barrel build interrupted.", file=sys.stderr, flush=True)
        return 130
    except (BarrelError, OSError, ValueError, MemoryError) as exc:
        print(f"Barrel build failed: {exc}", file=sys.stderr)
        return 1

    elapsed = time.perf_counter() - started
    entries = metadata.to_dict()["barrels"]
    print(f"Source Inverted Index : {source_path}")
    print(f"Output directory      : {output_directory}")
    print(f"Barrel capacity       : {metadata.barrel_capacity:,}")
    print(f"Generated barrels     : {metadata.barrel_count:,}")
    print(f"Total terms           : {metadata.total_terms:,}")
    print("Barrel distribution:")
    if entries:
        for entry in entries:
            print(
                f"  barrel_{entry['barrel_id']:05d}.jsonl: "
                f"{entry['term_count']:,} terms "
                f"(assigned IDs {entry['start_term_id']}-{entry['end_term_id']})"
            )
    else:
        print("  (no non-empty barrels)")
    print(f"Metadata file         : {metadata_path}")
    print(f"Total elapsed         : {elapsed:.2f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
