# CodeAtlas - Phase 5 Search and Ranking

## 1. Phase Overview

Phase 5 implements keyword search over the processed documents and the
Phase 3-4 file-based indexes. The completed path includes query processing,
lexicon lookup, selective barrel loading, OR-based candidate retrieval,
weighted TF-IDF ranking, result hydration, SearchService orchestration, and
the FastAPI `GET /api/search` endpoint.

This phase is keyword-only. It does not implement semantic or hybrid search,
autocomplete, pagination, dynamic indexing, or frontend integration.

## 2. Architecture and Responsibilities

- `backend/search_engine/query/query_processor.py` defines `ProcessedQuery`
  and `QueryProcessor`. It reuses the Phase 2 tokenizer, keeps the original
  query and ordered tokens, and derives unique tokens in first-occurrence
  order.
- `backend/search_engine/query/lexicon_lookup.py` defines `QueryTerm` and
  `LexiconLookup`. It resolves each unique token through the existing
  `Lexicon`, retains query order and document frequency, and ignores unknown
  terms.
- `backend/search_engine/search/candidate_retriever.py` defines
  `CandidatePosting`, `CandidateDocument`, and `CandidateRetriever`. It asks
  `BarrelStorage` to load only barrels containing requested term IDs, filters
  unrelated terms that happen to be in those barrels, and groups matching
  postings by document.
- `backend/search_engine/search/ranker.py` defines `RankedDocument` and
  `Ranker`. It applies the weighted TF-IDF formula below and sorts results
  deterministically.
- `backend/search_engine/search/document_store.py` defines `DocumentStore`.
  It reads the processed JSONL file line by line, indexes records by positive
  `doc_id`, and provides ordered `get()` and `get_many()` lookups. It preserves
  the source records and rejects malformed records and duplicate IDs.
- `backend/search_engine/search/result_hydrator.py` defines `ResultHydrator`
  and dedicated hydration errors. It fetches documents with `get_many()`,
  validates the fields needed for results, and retains ranking order.
- `backend/search_engine/search/models.py` defines the shared `SearchResult`
  model.
- `backend/search_engine/search/search_service.py` defines `SearchService`,
  which coordinates the components using injected dependencies and returns
  early when a query has no tokens, known terms, candidates, or ranked results.
- `backend/app/api/search.py` defines the response models, service factory,
  cached dependency, and `/api/search` route. The service is created lazily on
  first use and cached in application state; it is not rebuilt per request.

## 3. Query Processing

`QueryProcessor` calls the same `tokenize()` function used by Phase 2
preprocessing. That tokenizer uses the shared normalizer, which applies
Unicode NFC normalization, lowercases text, and normalizes whitespace while
retaining punctuation. The tokenizer recognizes technical forms such as
`C++`, `C#`, and `O(n)`.

The query processor does not introduce another tokenizer, remove stop words,
or apply stemming. It preserves the input as `raw_query`; `tokens` retain
token order and repeated terms, while `unique_tokens` retain the first
occurrence of each token.

## 4. Lexicon Lookup and Candidate Retrieval

`LexiconLookup` resolves `unique_tokens` in order. A token absent from the
Lexicon is ignored. For each known token it returns the term, term ID, and
document frequency.

Retrieval is OR-based: a document is a candidate when it has a posting for
any resolved query term. For a nonempty query, `CandidateRetriever` calls
`BarrelStorage.load_barrels_for_terms()` once. Barrel metadata maps the term
IDs to their term-ID-range barrels; each selected barrel is loaded once, and
unselected barrel files are not opened. Since a selected barrel can also
contain unrequested terms, the retriever filters records to the requested
term IDs before collecting postings.

Each candidate retains the title, body, and tag term frequencies for every
matching term. Candidate documents are ordered by ascending `doc_id`, and
their matches by ascending `term_id`. Repeated input term IDs do not create
duplicate matches.

## 5. Ranking

The default field weights are title `3.0`, body `1.0`, and tags `2.0`.
For each query term present in a candidate:

```text
TF_weighted = 3.0 × title_tf + 1.0 × body_tf + 2.0 × tag_tf
IDF = log((N + 1) / (DF + 1)) + 1
Score(d, q) = sum(TF_weighted(t, d) × IDF(t))
```

`N` is the total document count supplied to the ranker, and `DF` is the
Lexicon document frequency for that term. `log` is the natural logarithm
(`math.log`). A document score is the sum of contributions from its matching
query terms. The ranker sorts by descending score, then ascending `doc_id`
for ties; an optional result limit is applied after sorting.

The implemented formula does not apply document-length normalization,
query-coverage bonuses, or popularity/date weighting.

## 6. Result Hydration

`ResultHydrator` retrieves records through `DocumentStore.get_many()` and
returns one result per ranked document in the original ranking order. Missing
documents and malformed required fields raise dedicated hydration errors;
missing values are not replaced with defaults.

The public `SearchResult` schema is exactly:

```text
doc_id: int
score: float
title: str
body: str
tags: list[str]
```

There is no `source` field. The API response projects these same five fields
and does not expose the extra fields retained in the Phase 2 document records.

## 7. End-to-End Search Workflow

1. The API validates the required query and optional limit.
2. `SearchService` processes the query with the shared Phase 2 tokenizer.
3. Unique tokens are resolved against the Lexicon; unknown terms are ignored.
4. The candidate retriever loads only the relevant barrels and collects the
   union of documents matching the known terms.
5. The ranker scores candidates using the formula above and applies the limit.
6. The hydrator retrieves and validates the ranked documents.
7. The API returns the hydrated results in rank order.

The API service factory loads `data/processed/documents.jsonl`,
`indexes/lexicon/`, and `indexes/barrels/`. The project root is derived from
the application by default; `CODEATLAS_ROOT` can select another root. Indexes
and documents are not rebuilt on a request.

## 8. FastAPI Endpoint

```text
GET /api/search?q=...&limit=10
```

- `q` is required. Missing, empty, or whitespace-only queries receive HTTP
  `422`.
- `limit` is an optional positive integer, defaulting to `10`. Invalid or
  non-positive values receive HTTP `422`.
- A valid query with no known terms or no matches receives HTTP `200` with an
  empty `results` array.
- Internal service failures are not converted into successful empty results;
  they produce a generic server error response without exposing traceback
  details.

The response envelope is:

```json
{
  "query": "binary tree",
  "total": 1,
  "results": [
    {
      "doc_id": 101,
      "score": 4.25,
      "title": "Example title",
      "body": "Example body",
      "tags": ["trees", "binary-tree"]
    }
  ]
}
```

`total` is the number of results in this response (after the requested limit),
not a count of all matching documents.

## 9. Tests and Verification

Run the Phase 5 search, ranking, and API tests from the repository root:

```powershell
python -m pytest tests/test_search tests/test_ranking tests/test_api tests/integration -v
```

Leave `CODEATLAS_RUN_INTEGRATION` unset for this run; the seven real-data
integration cases will be collected but skipped. The test-only TestClient
dependency is pinned in `requirements-test.txt`. With backend runtime
dependencies installed, install and run those integration tests in PowerShell:

```powershell
$python = "backend\.venv\Scripts\python.exe"
& $python -m pip install -r requirements-test.txt
$env:CODEATLAS_RUN_INTEGRATION = "1"
& $python -m pytest tests/integration/test_search_integration.py -v
```

With `CODEATLAS_RUN_INTEGRATION` unset, the integration tests are skipped
without loading the generated data.

Recorded verification results:

- Full project regression: **628 passed**.
- Phase 5 tests with integration disabled: **143 passed, 7 skipped**.
- Opt-in real-data integration tests: **7 passed**.

The integration tests use the generated documents, Lexicon, and barrels. They
exercise the FastAPI endpoint and check result fields, ordering, limits,
unknown and empty queries, and consistency with the stored documents. These
results are correctness checks, not performance measurements.

## 10. Limitations and Future Work

- Search is exact keyword matching with OR candidate retrieval; phrase,
  proximity, semantic, and hybrid retrieval are not implemented.
- The ranker uses only title, body, and tag term frequencies with the formula
  above. Document length, query coverage, Stack Exchange score, view count,
  and creation date do not affect ranking.
- No latency or memory benchmarks are recorded for the search pipeline.
- `DocumentStore` and the loaded Lexicon are in-memory lookup structures;
  this implementation does not provide incremental index updates.
- The endpoint has a result limit but no pagination.
- Semantic search belongs to Phase 6, autocomplete to Phase 7, and frontend
  integration to Phase 9.

The broader roadmap item for popularity or date-based metadata ranking remains
outside the implemented Phase 5 ranking formula.
