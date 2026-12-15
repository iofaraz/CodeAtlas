"""Trie insertion, lookup, validation and traversal."""

import pytest

from search_engine.autocomplete.trie import Trie


def build(words):
    trie = Trie()
    for word, df in words:
        trie.insert(word, df)
    return trie


def test_insert_and_contains():
    trie = build([("binary", 5), ("tree", 3)])
    assert trie.contains("binary")
    assert "tree" in trie
    assert len(trie) == 2


def test_prefix_of_word_is_not_a_word():
    trie = build([("binary", 5)])
    assert not trie.contains("bin")
    assert not trie.contains("binaryx")


def test_empty_and_non_str_contains_false():
    trie = build([("a", 1)])
    assert not trie.contains("")
    assert not trie.contains(None)
    assert 5 not in trie


def test_duplicate_insertion_does_not_duplicate_and_updates_df():
    trie = build([("tree", 3), ("tree", 9)])
    assert len(trie) == 1
    assert trie.get_df("tree") == 9
    assert trie.search_prefix("tr") == ["tree"]


def test_prefix_rank_cache_is_lazy_bounded_and_invalidated_by_insert():
    trie = Trie(cache_size=2)
    for index in range(300):
        trie.insert(f"term{index:03d}", index + 1)

    assert trie._prefix_cache == {}
    for index in range(300):
        assert trie.search_prefix(f"term{index:03d}", 1) == [f"term{index:03d}"]
    assert len(trie._prefix_cache) == 256

    trie.insert("term000", 1000)
    assert not trie._prefix_cache
    assert trie.search_prefix("term", 1) == ["term000"]


def test_get_df_missing():
    trie = build([("tree", 3)])
    assert trie.get_df("tre") is None
    assert trie.get_df("zzz") is None
    assert trie.get_df("") is None


@pytest.mark.parametrize("bad", [None, 5, b"x"])
def test_insert_rejects_non_str(bad):
    with pytest.raises(TypeError):
        Trie().insert(bad)


def test_insert_rejects_empty_word():
    with pytest.raises(ValueError):
        Trie().insert("")


@pytest.mark.parametrize("bad", [-1])
def test_insert_rejects_negative_df(bad):
    with pytest.raises(ValueError):
        Trie().insert("a", bad)


@pytest.mark.parametrize("bad", [1.5, "3", None, True])
def test_insert_rejects_non_int_df(bad):
    with pytest.raises(TypeError):
        Trie().insert("a", bad)


@pytest.mark.parametrize("bad", [0, -1, 1.5, True])
def test_invalid_cache_size(bad):
    with pytest.raises(ValueError):
        Trie(cache_size=bad)


def test_iter_terms_is_sorted_and_complete():
    words = [("tree", 1), ("bin", 2), ("binary", 3), ("a", 4), ("tre", 5)]
    assert list(build(words).iter_terms()) == sorted(words)


def test_empty_trie():
    trie = Trie()
    assert len(trie) == 0
    assert trie.search_prefix("a") == []
    assert list(trie.iter_terms()) == []


def test_very_long_word_no_recursion_error():
    word = "a" * 5000
    trie = build([(word, 1)])
    assert trie.search_prefix("a") == [word]
    assert trie.contains(word)


def test_unicode_terms():
    trie = build([("café", 2), ("cafe", 1)])
    assert trie.search_prefix("caf") == ["café", "cafe"]
