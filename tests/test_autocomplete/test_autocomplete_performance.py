"""Loose latency guard (spec target: < 100 ms). Real numbers: scripts/benchmark_autocomplete.py."""

import random
import string
import time

from search_engine.autocomplete.trie import Trie


def test_prefix_query_latency_under_target():
    rng = random.Random(0)
    trie = Trie()
    words = set()
    while len(words) < 30000:
        words.add("".join(rng.choice(string.ascii_lowercase) for _ in range(rng.randint(3, 12))))
    for word in sorted(words):
        trie.insert(word, rng.randint(1, 1000))
    trie.search_prefix("a")  # warm: builds the cache once

    start = time.perf_counter()
    for prefix in ["a", "ab", "abc", "qu", "zz", "m", "mo", "mon"] * 50:
        trie.search_prefix(prefix, 5)
    per_query_ms = (time.perf_counter() - start) * 1000 / 400
    assert per_query_ms < 100
