# CodeAtlas — Data Flow Architecture

## 1. Current data flow

This document describes the current backend behavior. Source XML is
preprocessed into JSONL documents, then used to build file-based indexes and
semantic embeddings. The API consumes those artifacts and also accepts
individual dynamic document submissions, which are published in delta
generations.

```text
Posts.xml → XML extraction → HTML cleanup → shared tokenizer → processed documents
                                                        ├→ Lexicon / Forward Index / Inverted Index → barrels → keyword retrieval and ranking
                                                        └→ document embeddings → semantic retrieval
Lexicon → Trie → autocomplete
Keyword and semantic retrieval → optional hybrid fusion → FastAPI response
Document JSON/text → validation and durable allocation → delta generation
             → SQLite active-generation publication → search/autocomplete snapshot
```

## 2. Preprocessing and indexes

The preprocessing script reads `data/raw/Posts.xml` and writes the processed document JSONL and processing report under `data/processed/`. Phase 3 build scripts construct the Lexicon, Forward Index, and Inverted Index; the barrel builder partitions the inverted data. Actual file names and schemas are documented in [Indexing Data Contract](indexing-data-contract.md).

## 3. Search request flow

`GET /api/search` validates the query, positive result limit, and mode. Keyword mode normalizes and tokenizes the query, requires every unique term to resolve in the Lexicon, loads relevant barrels, retrieves the intersection of documents containing all query terms, ranks them with weighted title/body/tag TF-IDF plus bounded Stack Exchange score and view-count contributions, and hydrates results from the processed document store. An unresolved term or partial match yields no keyword result.

Semantic mode represents the query using the matching embedding model and searches the semantic index. Hybrid mode combines keyword and semantic results using Reciprocal Rank Fusion. These modes share the `/api/search` route; `/api/semantic-search` is also mounted for semantic and hybrid requests. Search, autocomplete, and semantic resources are warmed once during startup and cached. If semantic resources are unavailable, semantic requests fail with a generic unavailable response; keyword mode remains usable. Cold startup is longer because it loads these query artifacts before serving traffic. Dynamic submissions use the active fitted LSA model to embed only the submitted document, publish cumulative vectors against the new content generation, and expose the vector to semantic and hybrid retrieval.

The Next.js frontend calls the FastAPI search and autocomplete routes and
provides structured JSON and plain-text document submission, including local
single-file JSON and `.txt` import. Search results render only fields supplied
by the API; community score and views affect keyword ordering but are not
currently exposed in each result.

## 4. Autocomplete flow

```text
HTTP prefix → shared QueryProcessor normalization → cached Lexicon-backed Trie → df/alphabetical ranking → JSON suggestions
```

An empty or multi-token normalized prefix returns no suggestions. The app warms
and caches the Trie during startup so the first keystroke does not pay its
construction cost. Prefix ranking is cached lazily in a bounded LRU. The UI
debounce is 40 ms; request latency still depends on the running environment.

## 5. Semantic artifacts

The embedding build script builds corpus-fitted LSA artifacts. The configured semantic model/index is loaded during startup and cached. Retrieval quality and production performance remain unverified.

## 6. Dynamic publication and remaining work

The two submission routes are `POST /api/documents` and
`POST /api/documents/text`. Index construction and publication run in a worker
thread so they do not hold the ASGI event loop. A submission reserves ID/term
state in SQLite, builds immutable delta artifacts, validates them, and publishes by switching
the active generation pointer. Search and autocomplete readers capture a
generation snapshot. Semantic vectors for newly added documents are updated
incrementally for each new content generation without refitting the active
model. Manual browser acceptance and accessibility testing have been confirmed
by the user. Deployment and the 1,000-submission latency target remain
unverified.
