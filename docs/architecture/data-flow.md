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

`GET /api/search` validates the query, positive result limit, and mode. Keyword mode normalizes and tokenizes the query, resolves terms using the Lexicon, loads relevant barrels, retrieves OR candidates, ranks them with weighted title/body/tag TF-IDF, and hydrates results from the processed document store. It returns the established keyword result shape.

Semantic mode represents the query using the matching embedding model and searches the semantic index. Hybrid mode combines keyword and semantic results using Reciprocal Rank Fusion. These modes share the `/api/search` route; `/api/semantic-search` is also mounted for semantic and hybrid requests. Semantic resources load lazily and are cached. If they are unavailable, semantic requests fail with a generic unavailable response; keyword mode remains usable.

The Next.js frontend calls the FastAPI search and autocomplete routes and
provides structured JSON and plain-text document submission. Search results
render only metadata supplied by the API; keyword ranking does not use
community score or views.

## 4. Autocomplete flow

```text
HTTP prefix → shared QueryProcessor normalization → cached Lexicon-backed Trie → df/alphabetical ranking → JSON suggestions
```

An empty or multi-token normalized prefix returns no suggestions. The API builds and caches the Trie from the Lexicon on first use; it does not currently load the optional persisted Trie file. The deterministic test suite does not establish real-Lexicon latency.

## 5. Semantic artifacts

The embedding build script defaults to LSA. BGE/FastEmbed is optional and downloading its model requires an explicit command-line option. Model and semantic-index initialization occurs on the first semantic or hybrid request and is cached. Pretrained-model behavior against real data, retrieval quality, and production performance remain unverified.

## 6. Dynamic publication and remaining work

The two submission routes are `POST /api/documents` and
`POST /api/documents/text`. A submission reserves ID/term state in SQLite,
builds immutable delta artifacts, validates them, and publishes by switching
the active generation pointer. Search and autocomplete readers capture a
generation snapshot. Semantic coverage for newly added documents remains
pending until a compatible full-corpus LSA refresh is published. The frontend
and generation-aware backend behavior are implemented; browser acceptance,
deployment, and the 1,000-submission latency target remain unverified.
