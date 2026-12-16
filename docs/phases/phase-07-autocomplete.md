# Phase 7 — Autocomplete (Trie)

**Owner:** Asadullah

**Status:** Implemented and integrated in the FastAPI application. Startup warms the Lexicon-backed Trie; ranking caches are bounded and lazy. The real-corpus API check returned five suggestions in 22.5 ms after startup, and the frontend waits 40 ms before requesting them.

## 1. Objective

Suggest Lexicon terms for a typed prefix using a Trie, deterministic frequency-based ranking, and a FastAPI endpoint.

## 2. Architecture

```text
Phase 3 Lexicon JSONL → lexicon_reader → Trie → AutocompleteService → /api/autocomplete
                                                     ↑
                                      shared Phase 5 QueryProcessor
```

The service is independent of keyword and semantic ranking. It does not write to the Lexicon or assign term IDs. Startup loads the active Lexicon snapshot and builds the Trie before the app accepts traffic. The process caches the service and a bounded set of generation Tries. `trie_storage.py` can persist a Trie, but the API builds from the Lexicon rather than loading the optional saved file.

## 3. Data structures and behavior

- Trie nodes store character children, whether a node completes a word, its document frequency, and a cached list of the best completions.
- Higher document frequency ranks first; ties use alphabetical order. Results are deterministic.
- Cache construction is iterative and lazy. Prefix lookup walks the Trie; larger limits traverse the matching subtree.
- Prefix normalization uses `QueryProcessor.normalize`, shared with query processing and the Phase 2 tokenizer. Empty, whitespace-only, or multi-token normalized prefixes return no suggestions. Punctuation and technical terms follow the shared tokenizer's normalization.
- Terms are unigram Lexicon entries. The service does not complete only the last word of a multi-word prefix.

## 4. Interfaces and API contract

```python
Trie(cache_size=10)
Trie.insert(word, df=0) -> None
Trie.contains(word) -> bool
Trie.search_prefix(prefix, limit=5) -> list[str]
Trie.get_df(word) -> int | None
Trie.iter_terms() -> Iterator[tuple[str, int]]

AutocompleteService.from_lexicon(lexicon_path, normalizer=None)
AutocompleteService.from_saved_trie(trie_path, normalizer=None)
AutocompleteService.suggest(prefix, limit=5) -> list[str]
```

`GET /api/autocomplete?q=bin&limit=5` returns `{"query":"bin","suggestions":[...]}`. `q` is required (empty is allowed; maximum 100 characters). `limit` is an integer from 1 to 50, default 5. Invalid parameters return 422. Service-load failures return 503 and unexpected lookup failures return 500, with generic error details.

Errors include `LexiconFormatError`, `TrieFormatError`, `TrieWriteError`, and `FileNotFoundError`.

## 5. Files and persistence

The Phase 3 Lexicon JSONL rows contain `term_id`, `term`, and `df`. The reader validates positive contiguous IDs beginning at 1, strict alphabetical term ordering, and positive integer document frequencies. Blank or malformed rows raise a format error rather than being skipped.

The optional saved Trie at `indexes/autocomplete/trie.jsonl` contains a header with format `codeatlas-autocomplete-trie`, integer version `1`, and `term_count`; subsequent rows contain `[term, df]` pairs in strictly ascending term order. Loading validates the format, version, count, ordering, duplicates, and types. Saving uses a temporary file and atomic replacement. The Trie can be regenerated from the Lexicon.

Relevant implementation files are under `backend/search_engine/autocomplete/`; the build utility is `scripts/build_autocomplete.py`.

## 6. Testing and verification

Focused autocomplete tests use temporary files and deterministic inputs. The full-suite result and live timing are recorded in the requirements audit. The live autocomplete result is one machine-specific check, not a production-load guarantee. Concurrent service-level search/autocomplete checks and manual browser/accessibility acceptance have since been recorded; the benchmark does not represent a live HTTP load test.

The historical synthetic benchmark figures below are retained from an earlier environment and do not verify the current implementation or project performance targets.

| Historical measurement | Recorded value |
|---|---|
| Synthetic vocabulary | 200,000 random terms |
| Environment | Python 3.12.3 sandbox |
| Build plus first cache | 5.52 s |
| Query latency, 5,000 random prefixes | mean 0.0026 ms, p99 0.0053 ms, max 0.118 ms |

Those historical measurements are not reproducible from a benchmark command in this repository. Re-measurement against the real Lexicon on the project machine is still needed before making a latency claim.

## 7. Limitations

- Matching is prefix-only; fuzzy and infix search are not implemented.
- The Trie holds vocabulary in memory, and its first lookup pays the cache-build cost.
- Ranking uses document frequency and alphabetical tie-breaking only.
- Machine-specific live and concurrent service timings are recorded in the
  requirements audit; they do not establish production performance.

## 8. Application integration

`backend/app/main.py` mounts the autocomplete router once alongside search and semantic search. The service and Trie are warmed once at application startup and cached; autocomplete requests do not initialize semantic resources. Startup Trie construction reads the active Lexicon. The optional persisted Trie remains a build artifact and is not loaded by the API.

Build the optional persisted Trie with:

```powershell
backend\.venv\Scripts\python.exe scripts/build_autocomplete.py --lexicon indexes/lexicon --output indexes/autocomplete/trie.jsonl
```

Run focused tests with:

```powershell
backend\.venv\Scripts\python.exe -m pytest tests/test_autocomplete
```
