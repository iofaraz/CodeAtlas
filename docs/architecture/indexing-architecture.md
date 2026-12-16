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

Keyword candidate retrieval uses AND semantics: all unique query terms must resolve and a candidate must contain every term. The current ranker uses weighted TF-IDF over title, body, and tags, adds bounded Stack Exchange community-score and view-count contributions, and applies a deterministic result ordering. It does not use positions, document length, or creation date. Semantic and hybrid retrieval are additional Phase 6 paths documented in [Phase 6](../phases/phase-06-semantic-search.md).

## Storage and validation

Generated index files live under `indexes/` and are local build artifacts. JSONL schemas, ordering rules, and validation contracts are recorded in [Indexing Data Contract](indexing-data-contract.md). Phase reports record historical full-corpus measurements; those measurements are not guarantees of current performance or memory use.

## Dynamic generations and remaining work

Dynamic document addition is implemented separately from the immutable base
indexes. A submission adds delta artifacts for its document and newly reserved
terms, validates a complete generation, then changes the active-generation
pointer in SQLite. The base Lexicon and base index files are not rewritten.
Reader snapshots combine base and published delta data. See the Phase 8
contract for ID/term allocation, idempotency, recovery, and persistence rules.

Posting compression and positional search are not implemented. Concurrent
full rebuild publication is not claimed. Thirty full-corpus insertions have
been measured; the separate 1,000-insertion p99 target and large-corpus memory
targets remain unverified.
