"""Small deterministic fixtures shared by the semantic regression tests."""

import json
from pathlib import Path

import numpy as np

from backend.search_engine.preprocessing.tokenizer import tokenize

DIMENSION = 64
DOCUMENTS = [
    {"doc_id": 101, "title": "binary tree traversal", "body": "inorder traversal", "tags": ["tree"]},
    {"doc_id": 105, "title": "binary search tree", "body": "search tree traversal", "tags": ["binary-tree"]},
    {"doc_id": 110, "title": "balanced tree rotations", "body": "tree balancing", "tags": ["tree"]},
]


def write_jsonl(path: str | Path, records: list[dict]) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records),
        encoding="utf-8",
    )
    return path


class DeterministicWordModel:
    """Dependency-free word-hash model used only by local tests."""

    name = "tests/deterministic-word-hash"
    version = "1"
    dimension = DIMENSION

    def embed_documents(self, texts):
        return np.asarray([self.embed_query(text) for text in texts], dtype=np.float32)

    def embed_query(self, text):
        vector = np.zeros(self.dimension, dtype=np.float32)
        for token in set(tokenize(text)):
            # Built-in hash is randomized between processes; character sums are stable.
            index = sum((position + 1) * ord(char) for position, char in enumerate(token)) % self.dimension
            vector[index] += 1.0
        return vector
