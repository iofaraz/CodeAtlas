"""Phase 7 — Trie-based autocomplete."""

from .autocomplete_service import AutocompleteService, GenerationAwareAutocompleteService
from .lexicon_reader import LexiconFormatError, iter_lexicon_terms
from .trie import Trie
from .trie_storage import TrieFormatError, TrieWriteError, load_trie, save_trie

__all__ = [
    "AutocompleteService",
    "GenerationAwareAutocompleteService",
    "LexiconFormatError",
    "Trie",
    "TrieFormatError",
    "TrieWriteError",
    "iter_lexicon_terms",
    "load_trie",
    "save_trie",
]
