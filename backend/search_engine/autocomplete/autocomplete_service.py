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
    * multi-word prefixes complete the final token while preserving the
      already-entered words (for example, ``binary tr`` -> ``binary tree``)
    * unknown prefix -> []
"""

from __future__ import annotations

import logging
import unicodedata
from collections import OrderedDict
from pathlib import Path
from threading import RLock
from typing import Callable, Optional, Union

from ..indexing.delta_lexicon import LexiconReader
from ..indexing.generation_publication import GenerationPublisher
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
    def from_combined_lexicon(
        cls,
        lexicon: LexiconReader,
        normalizer: Optional[Normalizer] = None,
        cache_size: int = DEFAULT_CACHE_SIZE,
    ) -> "AutocompleteService":
        """Build a Trie from one explicitly selected combined Lexicon snapshot."""
        if not isinstance(lexicon, LexiconReader) or not callable(
            getattr(lexicon, "iter_terms", None)
        ):
            raise TypeError("lexicon must expose the combined Lexicon read interface")
        trie = Trie(cache_size=cache_size)
        for term, df in lexicon.iter_terms():
            trie.insert(term, df)
        # Ranking caches are populated on demand for requested prefixes. Do
        # not eagerly materialize completions for every Trie node.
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
        if not normalized:
            return []
        if " " not in normalized:
            return self._trie.search_prefix(normalized, limit)
        leading, separator, final_prefix = normalized.rpartition(" ")
        if not separator or not final_prefix:
            return []
        completions = self._trie.search_prefix(final_prefix, limit)
        return [f"{leading} {completion}" for completion in completions]

    @property
    def term_count(self) -> int:
        return len(self._trie)


class GenerationAwareAutocompleteService:
    """Autocomplete over the combined Lexicon in one leased generation.

    The bounded cache is keyed by immutable generation ID. Trie objects are
    built once per generation per application process and never mutated after
    construction. The publisher separately caches validated generation
    snapshots, so repeated requests do not reload the same artifacts.
    """

    def __init__(
        self,
        publisher: GenerationPublisher,
        normalizer: Optional[Normalizer] = None,
        *,
        cache_size: int = DEFAULT_CACHE_SIZE,
        generation_cache_size: int = 4,
    ) -> None:
        if not isinstance(publisher, GenerationPublisher):
            raise TypeError("publisher must be a GenerationPublisher")
        if isinstance(generation_cache_size, bool) or not isinstance(generation_cache_size, int):
            raise TypeError("generation_cache_size must be a positive integer")
        if generation_cache_size < 1:
            raise ValueError("generation_cache_size must be a positive integer")
        if isinstance(cache_size, bool) or not isinstance(cache_size, int) or cache_size < 1:
            raise ValueError("cache_size must be a positive integer")
        if normalizer is None:
            normalizer = resolve_default_normalizer()
        elif hasattr(normalizer, "normalize"):
            normalizer = normalizer.normalize
        if not callable(normalizer):
            raise TypeError("normalizer must be callable or provide .normalize()")
        self.publisher = publisher
        self.normalizer = normalizer
        self.cache_size = cache_size
        self.generation_cache_size = generation_cache_size
        self._services: OrderedDict[str, AutocompleteService] = OrderedDict()
        self._lock = RLock()

    def _for_snapshot(self, snapshot) -> AutocompleteService:
        generation_id = snapshot.generation_id
        with self._lock:
            service = self._services.get(generation_id)
            if service is not None:
                self._services.move_to_end(generation_id)
                return service
            service = AutocompleteService.from_combined_lexicon(
                snapshot.combined_lexicon,
                normalizer=self.normalizer,
                cache_size=self.cache_size,
            )
            self._services[generation_id] = service
            while len(self._services) > self.generation_cache_size:
                self._services.popitem(last=False)
            return service

    def suggest(self, prefix: str, limit: int = DEFAULT_LIMIT) -> list[str]:
        """Capture one generation and rank its published terms by DF and term."""
        if not isinstance(prefix, str):
            raise TypeError("prefix must be a str, got %s" % type(prefix).__name__)
        if isinstance(limit, bool) or not isinstance(limit, int):
            raise TypeError("limit must be an int, got %s" % type(limit).__name__)
        if limit < 0:
            raise ValueError("limit must be non-negative, got %d" % limit)
        with self.publisher.capture_snapshot() as snapshot:
            service = self._for_snapshot(snapshot)
            return service.suggest(prefix, limit)

    @property
    def cached_generation_ids(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(self._services)
