# CodeAtlas — System Architecture

## Current implementation

CodeAtlas is a Python/FastAPI backend with a Next.js browser frontend. The
backend indexes and searches Computer Science Stack Exchange questions and
supports individual dynamic document submissions.

| Area | Current implementation |
|---|---|
| Preprocessing | `lxml` XML parsing, HTML cleanup, and the shared regex tokenizer |
| Indexing | File-based Lexicon, Forward Index, Inverted Index, and barrels |
| Keyword search | All-query-term candidate retrieval and weighted title/body/tag TF-IDF ranking |
| Semantic search | Corpus-fitted LSA embeddings and semantic/hybrid retrieval |
| Autocomplete | In-memory Trie populated from the Phase 3 Lexicon |
| API | One FastAPI application in `backend/app/main.py` |
| Dynamic ingestion | Structured JSON and plain-text JSON envelope; SQLite-backed ID/idempotency state and immutable delta generations |
| UI | Next.js search, API-backed autocomplete, and document submission |

The current processed document contract and index formats are described in
[Indexing Data Contract](indexing-data-contract.md). The [Phase 8 contract](../phases/phase-08-dynamic-content-contract.md)
and [Phase 9 integration report](../phases/phase-09-frontend-integration.md)
describe ingestion and frontend behavior.

## API and resource lifecycle

The application exposes `/`, `/health`, `/api/search`, `/api/semantic-search`,
`/api/autocomplete`, `/api/documents`, and `/api/documents/text`. The `/api/search`
endpoint defaults to keyword mode and also accepts semantic and hybrid modes.
The frontend sends those search requests and autocomplete requests to the
backend, and sends submissions as JSON (no multipart upload).

Search, autocomplete, and semantic resources are warmed once during application
startup and cached in application state. This moves first-request initialization
out of API calls; it increases startup time on a cold machine. Semantic-resource
failures are logged and semantic requests report unavailability; keyword
requests do not depend on semantic resources. Submission publication state is
persisted under the configured data root.

Keyword results contain document ID, score, title, body, and tags. Ranking uses
weighted title/body/tag TF-IDF with small Stack Exchange score and view-count
signals. Semantic and hybrid results identify their source. Token proximity
ranking is not implemented. See the Phase 5 and Phase 6 reports for exact
behavior and validation.

## Data flow

```text
Posts.xml → preprocessing → processed documents
                               ├→ Lexicon / Forward Index / Inverted Index → barrels → keyword search
                               └→ document embeddings → semantic search → optional hybrid fusion
Lexicon → Trie → autocomplete
Search services → FastAPI routes
```

LSA is the supported semantic embedding method. Human-evaluated retrieval
quality and production performance remain unverified. Manual browser
acceptance and accessibility testing have been confirmed by the user; no
automated browser audit is claimed.

## Project targets and planned work

Dynamic indexing and the Next.js interface are implemented. A 30-insertion
full-corpus benchmark is recorded in the requirements audit; the Phase 8
1,000-insertion p99 and large-corpus memory targets remain open. Browser
acceptance is manually verified; deployment remains incomplete.
