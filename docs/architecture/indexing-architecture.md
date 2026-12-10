# CodeAtlas — Indexing Architecture

## Current implementation

CodeAtlas builds file-based Lexicon, Forward Index, Inverted Index, and barrel structures from preprocessed documents. The concrete schemas are defined in [Indexing Data Contract](indexing-data-contract.md); this page summarizes their roles and current relationships.

```text
data/processed/documents.jsonl
        ├→ Lexicon JSONL (term_id, term, df)
        ├→ Forward Index JSONL (document terms and field frequencies)
        └→ Inverted Index → term-range barrels and metadata
```

Build scripts in `scripts/` produce each structure. Search uses the Lexicon to resolve query terms, selects relevant barrels, retrieves candidate documents, ranks them, and hydrates results from the processed document store. The Phase 3 structures store field-specific term frequencies; they do not store token positions.

## Structure responsibilities

| Structure | Relationship | Current role |
|---|---|---|
| Lexicon | Term to term ID and document frequency | Lookup, term enumeration, autocomplete source |
| Forward Index | Document to terms and field frequencies | Index data and validation |
| Inverted Index | Term ID to document postings | Keyword candidate retrieval |
| Barrels | Term-range partitions of inverted postings | Load only partitions required by a query |

Autocomplete loads Lexicon terms into an in-memory Trie. Semantic embeddings are built separately and do not change the Phase 3 index formats.

## Search and ranking boundary

Keyword candidate retrieval uses OR semantics. The current ranker uses weighted TF-IDF over title, body, and tags and applies a deterministic result ordering. It does not use positions, document length, community score, views, or creation date. Semantic and hybrid retrieval are additional Phase 6 paths documented in [Phase 6](../phases/phase-06-semantic-search.md).

## Storage and validation

Generated index files live under `indexes/` and are local build artifacts. JSONL schemas, ordering rules, and validation contracts are recorded in [Indexing Data Contract](indexing-data-contract.md). Phase reports record historical full-corpus measurements; those measurements are not guarantees of current performance or memory use.

## Not implemented

Posting compression, positional search, incremental index updates, concurrent rebuilds, and dynamic document addition are future work. The original project targets for latency and memory have not been verified by the deterministic test suite.
