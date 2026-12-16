# CodeAtlas - Phase 5 Search and Ranking

## 1. Phase Overview

Phase 5 implements keyword search over the processed documents and the
Phase 3-4 file-based indexes. The completed path includes query processing,
lexicon lookup, selective barrel loading, AND/intersection candidate retrieval,
weighted TF-IDF ranking, result hydration, SearchService orchestration, and
the FastAPI `GET /api/search` endpoint.

The Phase 5 `SearchService` is keyword-only. Later Phase 6 integration adds
semantic and hybrid modes to `/api/search`; Phase 7 adds autocomplete. This
phase does not add pagination, dynamic indexing, or frontend integration.

## 2. Architecture and Responsibilities

- `backend/search_engine/query/query_processor.py` defines `ProcessedQuery`
  and `QueryProcessor`. It reuses the Phase 2 tokenizer, keeps the original
  query and ordered tokens, and derives unique tokens in first-occurrence
  order.
- `backend/search_engine/query/lexicon_lookup.py` defines `QueryTerm` and
  `LexiconLookup`. It resolves each unique token through the existing
  `Lexicon`, retains query order and document frequency, and reports which
  terms are unknown. `SearchService` returns no results unless all unique query
  terms resolve.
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

`LexiconLookup` resolves `unique_tokens` in order. Search requires every unique
query token to resolve; if any token is absent, the request returns no keyword
matches. For each resolved token lookup returns the term, term ID, and
document frequency.

Retrieval uses AND/intersection semantics: a document is a candidate only when
it has a posting for every resolved query term. For a nonempty query, `CandidateRetriever` calls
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
sublinear_tf(tf) = 0,                 when tf = 0
                   1 + ln(tf),        when tf > 0
TF_weighted = 3.0 × sublinear_tf(title_tf)
            + 1.0 × sublinear_tf(body_tf)
            + 2.0 × sublinear_tf(tag_tf)
IDF = log((N + 1) / (DF + 1)) + 1
Score(d, q) = sum(TF_weighted(t, d) × IDF(t))
```

`N` is the total document count supplied to the ranker, and `DF` is the
Lexicon document frequency for that term. `log` is the natural logarithm
(`math.log`). A document score is the sum of contributions from its matching
query terms. The ranker adds a bounded popularity contribution from two
Stack Exchange metadata fields:

```text
Metadata(d) = 0.05 × sign(score) × log(1 + abs(score))
            + 0.01 × log(1 + view_count)
Final(d, q) = Score(d, q) + Metadata(d)
```

The sublinear TF transform limits the advantage from repeating a term many
times in a long body while preserving the original contribution for one
occurrence. Community score and views can then break close relevance ties.
Missing values default to zero. The ranker sorts by descending final score,
then ascending `doc_id`; an optional
result limit is applied after sorting. Metadata is held in a small in-memory
index alongside document offsets, so ranking candidates does not parse their
full bodies.

The implemented formula does not apply document-length normalization,
query-coverage bonuses, creation-date weighting, or token-proximity scoring.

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
3. Unique tokens are resolved against the Lexicon; an unresolved token makes
   the query return no keyword matches.
4. The candidate retriever loads only the relevant barrels and intersects the
   postings, retaining documents matching every query term.
5. The ranker scores candidates using the formula above and applies the limit.
6. The hydrator retrieves and validates the ranked documents.
7. The API returns the hydrated results in rank order.

The API service factory loads `data/processed/documents.jsonl`,
`indexes/lexicon/`, and `indexes/barrels/`. The project root is derived from
the application by default; `CODEATLAS_ROOT` can select another root. Indexes
and documents are not rebuilt on a request.

## 8. FastAPI Endpoint

```text
GET /api/search?q=...&limit=10&mode=keyword
```

- `q` is required. Missing, empty, or whitespace-only queries receive HTTP
  `422`.
- `limit` is an optional positive integer, defaulting to `10`. Invalid or
  non-positive values receive HTTP `422`.
- `mode` accepts `keyword`, `semantic`, or `hybrid`; it defaults to
  `keyword`. An unsupported mode receives HTTP `422`.
- A valid query with no known terms or no matches receives HTTP `200` with an
  empty `results` array.
- Keyword results have `doc_id`, `score`, `title`, `body`, and `tags` fields.
  Semantic and hybrid results also include `source` (`semantic` or `hybrid`).
  The keyword `source` field is omitted, preserving the Phase 5 response shape.
- Semantic resource load failures return HTTP `503`. A semantic search
  `ValueError` is returned as generic HTTP `400`; unexpected service failures
  produce a generic server error.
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

`total` is the number of matching documents before paging. `offset` selects the
first result index and `limit` selects the page size. Keyword results are
ordered deterministically before this slice is returned.

## 9. Tests and Verification

Run the Phase 5 search, ranking, and API tests from the repository root:

```powershell
python -m pytest tests/test_search tests/test_ranking tests/test_api tests/integration -v
```

Leave `CODEATLAS_RUN_INTEGRATION` unset for this run; the seven real-data
integration cases will be collected but skipped. Test and API dependencies are
declared in `requirements-test.txt`. With backend runtime dependencies installed,
install and run those integration tests in PowerShell:

```powershell
$python = "backend\.venv\Scripts\python.exe"
& $python -m pip install -r requirements-test.txt
$env:CODEATLAS_RUN_INTEGRATION = "1"
& $python -m pytest tests/integration/test_search_integration.py -v
```

With `CODEATLAS_RUN_INTEGRATION` unset, the integration tests are skipped
without loading the generated data.

Historical verification recorded when the Phase 5 report was prepared:

- Phase 5 search, ranking, and API tests: **144 passed**.
- Complete repository suite: **791 passed, 7 skipped**.
- The three API test modules together: **32 passed**.
- `git diff --check`: passed.

Later historical repository records report separate full-suite runs of 961
passed, 7 skipped (Phase 8 acceptance) and 964 passed, 7 skipped (root README
at that time). The latest runtime-repair run is 985 passed, 7 skipped. Do not
interpret the older 791/7 result above as the current suite result.

The seven skips are opt-in real-data integration tests. Real pretrained-model
behavior, real-corpus semantic API integration, semantic quality, and
production performance are not established by these results.

Historical Phase 5 verification results:

- A full project regression at the time reported **628 passed**.
- A Phase 5 run reported **143 passed, 7 skipped**.
- An earlier opt-in real-data run reported **7 passed**.

The historical integration run used generated documents, Lexicon, and barrels
to exercise the keyword FastAPI endpoint and check result fields, ordering,
limits, unknown and empty queries, and stored-document consistency. These were
correctness checks, not performance measurements.

## 10. Limitations and Future Work

- Phase 5 retrieval is exact keyword matching with AND candidate retrieval;
  phrase and proximity retrieval are not implemented. Semantic and hybrid
  modes are added by Phase 6 integration and are documented in its report.
- Keyword ranking combines title/body/tag term frequencies with Stack Exchange
  score and view count. Document length, query coverage, creation date, and
  token proximity do not affect ranking.
- Machine-specific latency and memory measurements are maintained in the
  [requirements audit](../requirements-audit.md), not as Phase 5 guarantees.
- The base `DocumentStore` and loaded Lexicon are in-memory lookup structures;
  dynamic updates are handled by the separate Phase 8 generation system.
- The endpoint supports offset/limit pagination over the complete keyword
  candidate set.
- Autocomplete belongs to Phase 7. The Next.js integration is documented in
  Phase 9.

Date-based metadata ranking remains outside the implemented Phase 5 ranking
formula.
