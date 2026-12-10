"""Frequency ordering, tie-breaking and determinism."""

import random

from search_engine.autocomplete.trie import Trie


def build(pairs, **kw):
    trie = Trie(**kw)
    for word, df in pairs:
        trie.insert(word, df)
    return trie


def test_higher_df_first():
    trie = build([("cat", 1), ("car", 50), ("cap", 10)])
    assert trie.search_prefix("ca") == ["car", "cap", "cat"]


def test_ties_broken_lexicographically():
    trie = build([("cob", 5), ("coa", 5), ("coc", 5)])
    assert trie.search_prefix("co") == ["coa", "cob", "coc"]


def test_zero_df_terms_still_suggested_last():
    trie = build([("ab", 0), ("ac", 3)])
    assert trie.search_prefix("a") == ["ac", "ab"]


def test_insertion_order_does_not_change_results():
    pairs = [("t%d" % i, i % 4) for i in range(40)]
    expected = build(pairs).search_prefix("t", 8)
    for seed in range(5):
        shuffled = pairs[:]
        random.Random(seed).shuffle(shuffled)
        assert build(shuffled).search_prefix("t", 8) == expected


def test_repeated_calls_identical():
    trie = build([("x%d" % i, i % 3) for i in range(30)])
    first = trie.search_prefix("x", 7)
    assert all(trie.search_prefix("x", 7) == first for _ in range(5))


def test_cached_and_uncached_paths_agree():
    pairs = [("k%03d" % i, (i * 7) % 11) for i in range(200)]
    small = build(pairs, cache_size=3)   # limit 10 > cache -> traversal
    large = build(pairs, cache_size=50)  # limit 10 <= cache -> cached
    assert small.search_prefix("k", 10) == large.search_prefix("k", 10)
    assert small.search_prefix("k0", 10) == large.search_prefix("k0", 10)


def test_matches_brute_force_ranking():
    rng = random.Random(1)
    pairs = [("".join(rng.choice("abc") for _ in range(rng.randint(1, 6))), rng.randint(0, 9))
             for _ in range(300)]
    unique = dict(pairs)
    trie = build(list(unique.items()))
    for prefix in ["a", "b", "ab", "abc", "ca", "cc"]:
        expected = sorted((w for w in unique if w.startswith(prefix)),
                          key=lambda w: (-unique[w], w))[:5]
        assert trie.search_prefix(prefix, 5) == expected
