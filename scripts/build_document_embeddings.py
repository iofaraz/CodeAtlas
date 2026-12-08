"""Build indexes/semantic/ from the processed documents."""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from search_engine.semantic.document_embeddings import build_document_embeddings  # noqa: E402
from search_engine.semantic.embedding_model import FastEmbedModel  # noqa: E402
from search_engine.semantic.lsa_model import LsaModel  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("documents", type=Path, help="processed documents JSONL from Phase 2")
    parser.add_argument("--output", type=Path, default=ROOT / "indexes" / "semantic")
    parser.add_argument("--model-cache", type=Path, default=ROOT / "models")
    parser.add_argument("--batch-size", type=int, default=32)
    parser.add_argument("--download", action="store_true", help="allow the one-time model download")
    parser.add_argument("--method", choices=("lsa", "bge"), default="lsa",
                        help="lsa: fast, no pretrained model; bge: neural model")
    args = parser.parse_args()

    started = time.perf_counter()
    if args.method == "lsa":
        print("fitting LSA (no progress is shown during this step)...", flush=True)
        model = LsaModel.fit(args.documents)
        model.save(args.output)
    else:
        model = FastEmbedModel(cache_dir=args.model_cache, allow_download=args.download)
    def progress(done: int) -> None:
        if done % 500 == 0:
            rate = done / (time.perf_counter() - started)
            print(f"{done} embedded ({rate:.1f} docs/s)", flush=True)

    count = build_document_embeddings(
        args.documents, args.output, model, args.batch_size, progress
    )
    seconds = time.perf_counter() - started
    print(f"wrote {count} embeddings in {seconds:.1f}s ({count / max(seconds, 1e-9):.1f} docs/s)")


if __name__ == "__main__":
    main()
