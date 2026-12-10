"""Autocomplete service for CodeAtlas Phase 7.

Public contract (spec section 4.4):

    AutocompleteService.suggest(prefix: str, limit: int = 5) -> list[str]

Suggestions are normalized Lexicon terms, ranked by higher document frequency
then lexicographic order, never duplicated, never longer than ``limit``, and
deterministic. The service is read-only: it never modifies the Lexicon.

Normalization
-------------
The prefix is normalized with the shared query convention owned by Phase 5
(``search_engine.query.query_processor.QueryProcessor.normalize``). If that
module is not importable yet, a minimal fallback (Unicode NFKC, lower-case,
collapsed whitespace) is used and a warning is logged. To avoid any drift,
pass ``normalizer=`` explicitly in production wiring.

Policies (agreed defaults, easy to change):
    * empty / whitespace-only prefix  -> []
    * prefix that still contains whitespace after normalization -> []
      (Lexicon terms never contain spaces, so nothing can match)
    * unknown prefix -> []
"""

from __future__ import annotations

import logging
import unicodedata
from pathlib import Path
from typing import Callable, Optional, Union

from .lexicon_reader import iter_lexicon_terms
from .trie import DEFAULT_CACHE_SIZE, Trie
from .trie_storage import load_trie

logger = logging.getLogger(__name__)

PathLike = Union[str, Path]
Normalizer = Callable[[str], str]

DEFAULT_LIMIT = 5


class DefaultPrefixNormalizer:
    """Fallback normalizer used only when the shared QueryProcessor is absent."""

    def normalize(self, text: str) -> str:
        return " ".join(unicodedata.normalize("NFKC", text).lower().split())


def resolve_default_normalizer() -> Normalizer:
    """Return the shared Phase 5 normalizer, or the fallback with a warning."""
    try:
        from search_engine.query.query_processor import QueryProcessor  # type: ignore

        return QueryProcessor().normalize
    except (ImportError, TypeError) as exc:
        try:
            from backend.search_engine.query.query_processor import QueryProcessor

            return QueryProcessor().normalize
        except (ImportError, TypeError):
            logger.warning(
                "Shared QueryProcessor unavailable (%s); using fallback prefix normalization.", exc
            )
            return DefaultPrefixNormalizer().normalize


class AutocompleteService:
    """Frequency-ranked prefix suggestions over a Trie."""

    def __init__(self, trie: Trie, normalizer: Optional[Normalizer] = None) -> None:
        if not isinstance(trie, Trie):
            raise TypeError("trie must be a Trie, got %s" % type(trie).__name__)
        self._trie = trie
        if normalizer is None:
            normalizer = resolve_default_normalizer()
        elif hasattr(normalizer, "normalize"):
            normalizer = normalizer.normalize  # accept a QueryProcessor instance
        if not callable(normalizer):
            raise TypeError("normalizer must be callable or provide .normalize()")
        self._normalize: Normalizer = normalizer

    # ------------------------------------------------------------------ #
    # Construction helpers
    # ------------------------------------------------------------------ #
    @classmethod
    def from_lexicon(
        cls,
        lexicon_path: PathLike,
        normalizer: Optional[Normalizer] = None,
        cache_size: int = DEFAULT_CACHE_SIZE,
    ) -> "AutocompleteService":
        """Build the Trie by streaming the existing Lexicon.

        Raises:
            FileNotFoundError, LexiconFormatError: see ``iter_lexicon_terms``.
        """
        trie = Trie(cache_size=cache_size)
        for term, df in iter_lexicon_terms(lexicon_path):
            trie.insert(term, df)
        return cls(trie, normalizer)

    @classmethod
    def from_saved_trie(
        cls,
        trie_path: PathLike,
        normalizer: Optional[Normalizer] = None,
        cache_size: int = DEFAULT_CACHE_SIZE,
    ) -> "AutocompleteService":
        """Load a Trie persisted by ``save_trie``.

        Raises:
            FileNotFoundError, TrieFormatError: see ``load_trie``.
        """
        return cls(load_trie(trie_path, cache_size=cache_size), normalizer)

    # ------------------------------------------------------------------ #
    # Public API
    # ------------------------------------------------------------------ #
    def suggest(self, prefix: str, limit: int = DEFAULT_LIMIT) -> list[str]:
        """Return up to ``limit`` normalized term suggestions for ``prefix``.

        Raises:
            TypeError: ``prefix`` is not a str or ``limit`` is not an int.
            ValueError: ``limit`` is negative.
        """
        if not isinstance(prefix, str):
            raise TypeError("prefix must be a str, got %s" % type(prefix).__name__)
        if isinstance(limit, bool) or not isinstance(limit, int):
            raise TypeError("limit must be an int, got %s" % type(limit).__name__)
        if limit < 0:
            raise ValueError("limit must be non-negative, got %d" % limit)

        normalized = self._normalize(prefix)
        if not normalized or any(ch.isspace() for ch in normalized):
            return []
        return self._trie.search_prefix(normalized, limit)

    @property
    def term_count(self) -> int:
        return len(self._trie)
