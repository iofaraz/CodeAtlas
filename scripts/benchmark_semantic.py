"""Measure index load time, memory and query latency.

  --synthetic N   random vectors; measures storage and similarity only
  (default)       the built index and the real model
"""
from __future__ import annotations

import argparse
import statistics
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from search_engine.semantic.embedding_storage import load_embeddings, save_embeddings  # noqa: E402
from search_engine.semantic.similarity import top_k, unit_vector  # noqa: E402

QUERIES = [
    "How can I make a program run faster?",
    "binary tree traversal",
    "why does my recursion overflow the stack",
    "difference between a hash map and a balanced tree",
    "remove duplicates from a list",
]


def report(label: str, timings: list[float]) -> None:
    timings = sorted(timings)
    p95 = timings[int(0.95 * (len(timings) - 1))]
    print(f"{label}: median {statistics.median(timings):.1f} ms, p95 {p95:.1f} ms")


def timed_load(directory: Path):
    started = time.perf_counter()
    index = load_embeddings(directory)
    print(f"documents {len(index)}, load {time.perf_counter() - started:.2f} s, "
          f"matrix {index.matrix.nbytes / 1e6:.1f} MB")
    return index


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--synthetic", type=int)
    parser.add_argument("--index", type=Path, default=ROOT / "indexes" / "semantic")
    parser.add_argument("--model-cache", type=Path, default=ROOT / "models")
    args = parser.parse_args()
    rng = np.random.default_rng(0)

    if args.synthetic:
        with tempfile.TemporaryDirectory() as temporary:
            records = ((i, rng.standard_normal(384)) for i in range(1, args.synthetic + 1))
            save_embeddings(temporary, records, model_name="synthetic",
                            model_version="0", dimension=384)
            index = timed_load(Path(temporary))
        timings = []
        for _ in range(100):
            query = unit_vector(rng.standard_normal(384))
            started = time.perf_counter()
            top_k(index.doc_ids, index.matrix @ query, 10)
            timings.append((time.perf_counter() - started) * 1000)
        report("similarity + top-10", timings)
        return

    from search_engine.semantic.lsa_model import load_query_model

    index = timed_load(args.index)
    model = load_query_model(args.index, index.metadata, args.model_cache)
    timings = []
    for query in QUERIES * 20:
        started = time.perf_counter()
        vector = unit_vector(model.embed_query(query))
        if vector is not None:  # None: no word of the query is known to the model
            top_k(index.doc_ids, index.matrix @ vector, 10)
        timings.append((time.perf_counter() - started) * 1000)
    report("query embedding + similarity + top-10", timings)


if __name__ == "__main__":
    main()
