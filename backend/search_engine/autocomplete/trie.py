"""Trie with cached top-k suggestions for CodeAtlas Phase 7 autocomplete.

Each node stores its children, whether it ends a term, the term's document
frequency (``df``) and a cached list of the best ``cache_size`` completions in
its subtree. Suggestions are ordered by:

    1. higher ``df`` first
    2. lexicographic order (Python string comparison) to break ties

so results are fully deterministic.

The Trie stores terms exactly as given. It does NOT normalize: the
``AutocompleteService`` normalizes prefixes with the shared query convention,
and the Lexicon already holds normalized terms.

Lookup cost for ``limit <= cache_size`` is O(len(prefix)). Larger limits fall
back to a subtree traversal that selects the best ``limit`` with a heap.

Caches are rebuilt lazily after inserts, so bulk loading stays fast.
"""

from __future__ import annotations

import heapq
from typing import Iterator, Optional

DEFAULT_CACHE_SIZE = 10


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


class _Node:
    __slots__ = ("children", "is_word", "df", "top")

    def __init__(self) -> None:
        self.children: dict[str, _Node] = {}
        self.is_word = False
        self.df = 0
        # Cached best completions as (-df, word), ascending (= best first).
        self.top: list[tuple[int, str]] = []


class Trie:
    """Character Trie supporting frequency-ranked prefix search."""

    def __init__(self, cache_size: int = DEFAULT_CACHE_SIZE) -> None:
        if not _is_int(cache_size) or cache_size < 1:
            raise ValueError("cache_size must be a positive integer, got %r" % (cache_size,))
        self._cache_size = cache_size
        self._root = _Node()
        self._size = 0
        self._cache_valid = True

    # ------------------------------------------------------------------ #
    # Insertion
    # ------------------------------------------------------------------ #
    def insert(self, word: str, df: int = 0) -> None:
        """Insert ``word`` with document frequency ``df``.

        Inserting a word that already exists does not create a duplicate; its
        ``df`` is replaced by the new value (last insert wins).

        Raises:
            TypeError: ``word`` is not a str, or ``df`` is not an int.
            ValueError: ``word`` is empty or ``df`` is negative.
        """
        if not isinstance(word, str):
            raise TypeError("word must be a str, got %s" % type(word).__name__)
        if not word:
            raise ValueError("word must not be empty")
        if not _is_int(df):
            raise TypeError("df must be an int, got %s" % type(df).__name__)
        if df < 0:
            raise ValueError("df must be non-negative, got %d" % df)

        node = self._root
        for char in word:
            child = node.children.get(char)
            if child is None:
                child = _Node()
                node.children[char] = child
            node = child

        if not node.is_word:
            node.is_word = True
            self._size += 1
        node.df = df
        self._cache_valid = False

    # ------------------------------------------------------------------ #
    # Queries
    # ------------------------------------------------------------------ #
    def contains(self, word: str) -> bool:
        """True only if ``word`` was inserted as a complete term.

        A pure prefix of a longer term (e.g. ``"bin"`` when only ``"binary"``
        exists) returns False. Non-str and empty input return False.
        """
        if not isinstance(word, str) or not word:
            return False
        node = self._find(word)
        return node is not None and node.is_word

    def search_prefix(self, prefix: str, limit: int = 5) -> list[str]:
        """Return up to ``limit`` terms starting with ``prefix``, best first.

        The prefix itself is included if it is a complete term. An empty
        prefix, an unknown prefix, or ``limit == 0`` returns ``[]``.

        Raises:
            TypeError: ``prefix`` is not a str, or ``limit`` is not an int.
            ValueError: ``limit`` is negative.
        """
        if not isinstance(prefix, str):
            raise TypeError("prefix must be a str, got %s" % type(prefix).__name__)
        if not _is_int(limit):
            raise TypeError("limit must be an int, got %s" % type(limit).__name__)
        if limit < 0:
            raise ValueError("limit must be non-negative, got %d" % limit)
        if limit == 0 or not prefix:
            return []

        node = self._find(prefix)
        if node is None:
            return []

        if limit <= self._cache_size:
            self._ensure_cache()
            return [word for _, word in node.top[:limit]]

        best = heapq.nsmallest(limit, self._iter_subtree(node, prefix))
        return [word for _, word in best]

    def get_df(self, word: str) -> Optional[int]:
        """Return the stored ``df`` of a complete term, or None if absent."""
        if not isinstance(word, str) or not word:
            return None
        node = self._find(word)
        if node is None or not node.is_word:
            return None
        return node.df

    def iter_terms(self) -> Iterator[tuple[str, int]]:
        """Yield every ``(term, df)`` in ascending lexicographic order."""
        stack: list[tuple[_Node, str]] = [(self._root, "")]
        while stack:
            node, word = stack.pop()
            if node.is_word:
                yield word, node.df
            for char in sorted(node.children, reverse=True):
                stack.append((node.children[char], word + char))

    def __len__(self) -> int:
        return self._size

    def __contains__(self, word: object) -> bool:
        return isinstance(word, str) and self.contains(word)

    @property
    def cache_size(self) -> int:
        return self._cache_size

    # ------------------------------------------------------------------ #
    # Internals
    # ------------------------------------------------------------------ #
    def _find(self, text: str) -> Optional[_Node]:
        node = self._root
        for char in text:
            node = node.children.get(char)
            if node is None:
                return None
        return node

    def _ensure_cache(self) -> None:
        if self._cache_valid:
            return
        k = self._cache_size
        # Iterative post-order so very long terms cannot hit the recursion limit.
        stack: list[tuple[_Node, str, bool]] = [(self._root, "", False)]
        while stack:
            node, word, children_done = stack.pop()
            if not children_done:
                stack.append((node, word, True))
                for char, child in node.children.items():
                    stack.append((child, word + char, False))
            else:
                candidates: list[tuple[int, str]] = []
                if node.is_word:
                    candidates.append((-node.df, word))
                for child in node.children.values():
                    candidates.extend(child.top)
                node.top = heapq.nsmallest(k, candidates)
        self._cache_valid = True

    @staticmethod
    def _iter_subtree(start: _Node, prefix: str) -> Iterator[tuple[int, str]]:
        stack: list[tuple[_Node, str]] = [(start, prefix)]
        while stack:
            node, word = stack.pop()
            if node.is_word:
                yield (-node.df, word)
            for char, child in node.children.items():
                stack.append((child, word + char))
