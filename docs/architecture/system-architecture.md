# CodeAtlas — System Architecture

## Current implementation

This document records the implemented system as of the current cleanup. CodeAtlas is a Python backend that indexes and searches Computer Science Stack Exchange questions. There is no frontend or dynamic document-ingestion interface in the repository.

| Area | Current implementation |
|---|---|
| Preprocessing | `lxml` XML parsing, HTML cleanup, and the shared regex tokenizer |
| Indexing | File-based Lexicon, Forward Index, Inverted Index, and barrels |
| Keyword search | OR candidate retrieval and weighted title/body/tag TF-IDF ranking |
| Semantic search | LSA by default; optional BGE/FastEmbed runtime and semantic/hybrid retrieval |
| Autocomplete | In-memory Trie populated from the Phase 3 Lexicon |
| API | One FastAPI application in `backend/app/main.py` |
| UI and ingestion | Not implemented |

The current processed document contract and index formats are described in [Indexing Data Contract](indexing-data-contract.md). The project roadmap describes later planned phases; planned work is not part of the current application unless stated here.

## API and resource lifecycle

The application exposes `/`, `/health`, `/api/search`, `/api/semantic-search`, and `/api/autocomplete`. The `/api/search` endpoint defaults to keyword mode and also accepts semantic and hybrid modes. The separate semantic route remains available. Keyword, semantic, and autocomplete routers are registered once in the existing app.

Search, autocomplete, and semantic resources are initialized lazily and cached in application state. Semantic-resource failures return a generic unavailable response for semantic requests; keyword requests do not initialize or depend on semantic resources.

Keyword results contain document ID, score, title, body, and tags. Semantic and hybrid results identify their source. Search does not currently rank using view count, score, creation date, or term positions. See the Phase 5 and Phase 6 reports for exact behavior and validation.

## Data flow

```text
Posts.xml → preprocessing → processed documents
                               ├→ Lexicon / Forward Index / Inverted Index → barrels → keyword search
                               └→ document embeddings → semantic search → optional hybrid fusion
Lexicon → Trie → autocomplete
Search services → FastAPI routes
```

The optional BGE embedding build requires explicit download permission and model assets. LSA is the default embedding build method. No claim is made here about pretrained-model quality, real-corpus semantic API integration, or production performance; those remain unverified.

## Project targets and planned work

The roadmap includes latency, memory, dynamic-ingestion, frontend, and deployment targets. These are targets, not measured outcomes. Dynamic indexing, a Next.js interface, deployment, and performance verification remain future work.
