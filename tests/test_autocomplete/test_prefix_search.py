"""Prefix search behaviour on the Trie."""

import pytest

from search_engine.autocomplete.trie import Trie

WORDS = [("binary", 10), ("binary-search", 8), ("binary-tree", 12), ("bin", 1),
         ("tree", 7), ("tree-height", 2), ("tree-traversal", 4)]


@pytest.fixture
def trie():
    t = Trie()
    for word, df in WORDS:
        t.insert(word, df)
    return t


def test_prefix_matches(trie):
    assert trie.search_prefix("binary-") == ["binary-tree", "binary-search"]


def test_exact_word_is_included_with_longer_terms(trie):
    result = trie.search_prefix("tree")
    assert "tree" in result and "tree-height" in result and "tree-traversal" in result


def test_complete_word_that_is_also_prefix(trie):
    assert trie.search_prefix("bin", 10) == ["binary-tree", "binary", "binary-search", "bin"]


def test_missing_prefix(trie):
    assert trie.search_prefix("zzz") == []
    assert trie.search_prefix("binaryx") == []


def test_empty_prefix(trie):
    assert trie.search_prefix("") == []


def test_limit_zero(trie):
    assert trie.search_prefix("bin", 0) == []


def test_limit_larger_than_matches(trie):
    assert len(trie.search_prefix("tree", 100)) == 3


def test_limit_beyond_cache_uses_full_selection():
    trie = Trie(cache_size=2)
    for i in range(10):
        trie.insert("w%02d" % i, i)
    assert trie.search_prefix("w", 5) == ["w09", "w08", "w07", "w06", "w05"]
    assert trie.search_prefix("w", 2) == ["w09", "w08"]


def test_case_sensitive_trie(trie):
    assert trie.search_prefix("BIN") == []


@pytest.mark.parametrize("bad", [None, 5])
def test_prefix_type_error(trie, bad):
    with pytest.raises(TypeError):
        trie.search_prefix(bad)


def test_limit_validation(trie):
    with pytest.raises(ValueError):
        trie.search_prefix("b", -1)
    for bad in (1.5, "3", None, True):
        with pytest.raises(TypeError):
            trie.search_prefix("b", bad)


def test_cache_refreshes_after_insert(trie):
    assert trie.search_prefix("bin", 1) == ["binary-tree"]
    trie.insert("binary-heap", 99)
    assert trie.search_prefix("bin", 1) == ["binary-heap"]


def test_no_duplicates_in_results(trie):
    result = trie.search_prefix("b", 50)
    assert len(result) == len(set(result))
