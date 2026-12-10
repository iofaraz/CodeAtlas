# Phase 7 — Autocomplete (Trie)

**Owner:** Asadullah

## 1. Objective

Suggest Lexicon terms as the user types a prefix (`bin` → `binary-tree`, `binary`, `binary-search`), using a Trie built from the existing Lexicon, with deterministic frequency-based ranking and a FastAPI endpoint.

## 2. Architecture

```text
Lexicon (JSONL, read-only) ──► lexicon_reader ──► Trie ──► AutocompleteService ──► router (/api/autocomplete)
                                                   │              ▲
                                            trie_storage          └── shared query normalizer (Phase 5)
                                          (optional persistence)
```

The autocomplete package is independent of keyword and semantic ranking. It never writes to the Lexicon and never assigns term IDs.

## 3. Data structures

- **`_Node`** (`__slots__`): `children: dict[char, _Node]`, `is_word`, `df`, and `top` — a cached list of the best `cache_size` completions `(-df, word)` in the node's subtree.
- **`Trie`**: root node, term count, `cache_size` (default 10), lazy cache-valid flag.
- The Trie is intentionally materialized in memory (vocabulary only). No postings or documents are stored.

## 4. Algorithms

- **Insert:** walk/create one node per character, O(len(word)). Re-inserting a word replaces its `df` (last wins) and never duplicates it.
- **Ranking:** higher `df` first, ties broken by lexicographic order. Fully deterministic and independent of insertion order.
- **Cache build:** a single iterative post-order pass merges each node's own term and its children's cached lists, keeping the best `k` with `heapq.nsmallest`. It runs lazily on the first query after inserts, so bulk loading is cheap and long terms cannot cause recursion errors.
- **Search:** walk to the prefix node, O(len(prefix)). If `limit <= cache_size`, return the cached list. Otherwise traverse the subtree and select the best `limit` with a heap.
- **Normalization:** the service normalizes the prefix with the shared Phase 5 `QueryProcessor.normalize` (a minimal fallback is used, with a logged warning, if it is not importable). A normalized prefix that is empty or contains whitespace returns `[]`.

## 5. Public interfaces

```python
Trie(cache_size=10)
Trie.insert(word, df=0) -> None
Trie.contains(word) -> bool
Trie.search_prefix(prefix, limit=5) -> list[str]
Trie.get_df(word) -> int | None
Trie.iter_terms() -> Iterator[tuple[str, int]]       # ascending order

AutocompleteService(trie, normalizer=None)
AutocompleteService.from_lexicon(lexicon_path, normalizer=None)
AutocompleteService.from_saved_trie(trie_path, normalizer=None)
AutocompleteService.suggest(prefix, limit=5) -> list[str]

save_trie(trie, path) -> int          load_trie(path) -> Trie
build_autocomplete_router(get_service) -> fastapi.APIRouter
```

**HTTP:** `GET /api/autocomplete?q=bin&limit=5` returns `{"query": "bin", "suggestions": [...]}`. `q` is required (empty allowed, max 100 chars) and `limit` is 1–50 (default 5); invalid parameters return 422. If the service cannot be loaded the endpoint returns 503, and unexpected failures return 500. Both use generic messages with no paths or tracebacks.

**Errors:** `LexiconFormatError`, `TrieFormatError` (both `ValueError`), `TrieWriteError` (`OSError`), `FileNotFoundError`.

**Policies:** empty prefix → `[]`; unknown prefix → `[]`; `limit=0` → `[]`.

## 6. File structure

```text
backend/search_engine/autocomplete/
    __init__.py  trie.py  lexicon_reader.py  trie_storage.py
    autocomplete_service.py  router.py
scripts/build_autocomplete.py        scripts/benchmark_autocomplete.py
tests/test_autocomplete/
    test_trie.py  test_prefix_search.py  test_suggestion_ranking.py
    test_autocomplete_service.py  test_autocomplete_api.py  test_autocomplete_performance.py
docs/phases/phase-07-autocomplete.md
```

**Persistence format** (`indexes/autocomplete/trie.jsonl`, optional): JSONL with the header `{"format": "codeatlas-autocomplete-trie", "format_version": 1, "term_count": N}`, then one `["term", df]` per line in strictly ascending term order. It is validated on load (format, version, count, ordering/duplicates, types), written atomically (temp file + `os.replace`), and can always be regenerated from the Lexicon.

## 7. Testing

`python -m pytest tests/test_autocomplete` — 105 tests, all passing. They cover insertion, duplicates, prefix and exact-word matches, missing and empty prefixes, mixed-case/whitespace normalization, limits, frequency ordering, tie-breaking and determinism (including comparison with brute-force ranking), Lexicon parsing errors, persistence round-trip and corruption cases, failed-save safety, and the API (format, validation, 503/500 without leaks).

Tests use temporary directories, no network, and no real indexes.

## 8. Performance measurements

`python scripts/benchmark_autocomplete.py --terms 200000 --queries 5000`

| Item | Value |
|---|---|
| Vocabulary | 200,000 **synthetic** random terms (not the real Lexicon) |
| Environment | Anthropic sandbox container, Python 3.12.3 (not the project machine) |
| Build + first cache build | 5.52 s |
| Query latency (5,000 random prefixes, limit 5) | mean 0.0026 ms, median 0.0026 ms, p99 0.0053 ms, max 0.118 ms |

This is in-process lookup time only and excludes HTTP and JSON overhead. **TODO before claiming the < 100 ms target:** re-run on the project machine against the real Lexicon (`--lexicon <path>`) and record the vocabulary size and hardware here.

## 9. Limitations

- Prefix-only matching; there is no fuzzy or typo-tolerant matching and no infix search.
- Terms are unigram Lexicon entries, so a multi-word prefix (e.g. `binary tr`) returns `[]`; completing only the last word is not implemented.
- Ranking uses document frequency only, with no personalization or query-log popularity.
- The whole vocabulary lives in memory. The first query after startup or inserts pays a one-off cache build (about 5.5 s for 200k terms in the benchmark, mostly insertion).
- The Lexicon reader assumes JSONL with `term` and `df` fields. Blank or invalid lines raise errors rather than being skipped.
- The normalization fallback is only an approximation of the Phase 2 convention.

## 10. Integration instructions

1. Build or persist (optional): `python scripts/build_autocomplete.py --lexicon indexes/lexicon --output indexes/autocomplete/trie.jsonl`
2. In the existing FastAPI app, add a cached loader and mount the router (no new app is created):

```python
from functools import lru_cache
from search_engine.autocomplete import AutocompleteService
from search_engine.autocomplete.router import build_autocomplete_router
from search_engine.query.query_processor import QueryProcessor

@lru_cache(maxsize=1)
def get_autocomplete_service() -> AutocompleteService:
    return AutocompleteService.from_lexicon(
        "indexes/lexicon", normalizer=QueryProcessor().normalize
    )

app.include_router(build_autocomplete_router(get_autocomplete_service))
```

3. Run the regression suite: `python -m pytest --basetemp=.\.pytest-tmp-full`, then delete `.pytest-tmp-full`.

**Shared-contract confirmations needed:** the empty-prefix policy, the `df`-then-alphabetical ordering, the 1–50 `limit` range, and the `QueryProcessor` import path (`search_engine.query.query_processor`).
