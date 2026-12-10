# CodeAtlas — Data Flow Architecture

## 1. Current data flow

This document describes the current backend behavior. The source XML is preprocessed into JSONL documents, then used to build file-based indexes and semantic embeddings. The API consumes those generated artifacts; it does not accept new documents for incremental indexing.

```text
Posts.xml → XML extraction → HTML cleanup → shared tokenizer → processed documents
                                                        ├→ Lexicon / Forward Index / Inverted Index → barrels → keyword retrieval and ranking
                                                        └→ document embeddings → semantic retrieval
Lexicon → Trie → autocomplete
Keyword and semantic retrieval → optional hybrid fusion → FastAPI response
```

## 2. Preprocessing and indexes

The preprocessing script reads `data/raw/Posts.xml` and writes the processed document JSONL and processing report under `data/processed/`. Phase 3 build scripts construct the Lexicon, Forward Index, and Inverted Index; the barrel builder partitions the inverted data. Actual file names and schemas are documented in [Indexing Data Contract](indexing-data-contract.md).

## 3. Search request flow

`GET /api/search` validates the query, positive result limit, and mode. Keyword mode normalizes and tokenizes the query, resolves terms using the Lexicon, loads relevant barrels, retrieves OR candidates, ranks them with weighted title/body/tag TF-IDF, and hydrates results from the processed document store. It returns the established keyword result shape.

Semantic mode represents the query using the matching embedding model and searches the semantic index. Hybrid mode combines keyword and semantic results using Reciprocal Rank Fusion. These modes share the `/api/search` route; `/api/semantic-search` is also mounted for semantic and hybrid requests. Semantic resources load lazily and are cached. If they are unavailable, semantic requests fail with a generic unavailable response; keyword mode remains usable.

The backend exposes results directly through FastAPI. A Next.js frontend is planned but is not present in the current repository. Metadata signals such as community score and views are not included in the current ranking.

## 4. Autocomplete flow

```text
HTTP prefix → shared QueryProcessor normalization → cached Lexicon-backed Trie → df/alphabetical ranking → JSON suggestions
```

An empty or multi-token normalized prefix returns no suggestions. The API builds and caches the Trie from the Lexicon on first use; it does not currently load the optional persisted Trie file. The deterministic test suite does not establish real-Lexicon latency.

## 5. Semantic artifacts

The embedding build script defaults to LSA. BGE/FastEmbed is optional and downloading its model requires an explicit command-line option. Model and semantic-index initialization occurs on the first semantic or hybrid request and is cached. Pretrained-model behavior against real data, retrieval quality, and production performance remain unverified.

## 6. Future flows

Dynamic document addition, concurrent index updates, frontend rendering, and deployment are roadmap items and are not current data paths. No incremental-ingestion guarantee or measured response-time target is claimed.
