# Frontend handoff

## Current implementation

The current frontend is a Next.js 14 App Router application. Search and
autocomplete use the FastAPI adapter in `lib/api.ts`; there is no mock-backed
search service. `lib/search.ts` only tokenizes the query for result highlighting.

The search UI supports keyword, semantic, and hybrid modes through
`GET /api/search`. Autocomplete uses `GET /api/autocomplete`. Results render
only fields returned by the API. Unsupported filters and pagination are not
presented as functional backend controls.

The submission UI supports one structured JSON object through
`POST /api/documents` and plain text through the JSON envelope at
`POST /api/documents/text`. It does not support file uploads or batches. The
client reuses the same idempotency key for retries of unchanged input and maps
indexed, duplicate, pending, validation, conflict, and server-error responses
to explicit feedback. Success is displayed only after a backend receipt.

## Configuration and startup

Install frontend dependencies with `npm ci` from `frontend/`. Set
`NEXT_PUBLIC_API_BASE_URL` in `frontend/.env.local` when FastAPI is not at
`http://localhost:8000`. The backend must allow the browser origin through
`CODEATLAS_CORS_ORIGINS`. `CODEATLAS_ROOT` selects the backend data root.

A fresh clone has no corpus or generated indexes. Follow the root README to
obtain `Posts.xml`, preprocess it, build keyword indexes, and optionally build
LSA artifacts. Keyword search needs processed documents, a Lexicon, and barrel
data; semantic/hybrid modes need compatible LSA artifacts. Dynamic SQLite state
and generation files are runtime data and must be kept together with their base
data if preserving submitted documents.

## Verification record

Current frontend checks passed: `npm run typecheck`, `npm run lint`, and
`npm run build`. The Node API adapter suite reported 10 passing tests. The
backend API, configuration, CORS, and autocomplete API focused run reported 54
passing tests. These are automated checks, not browser acceptance. Pytest
reported a cache-directory permission warning while the suite passed.

The most recent full backend result recorded in the root README is 964 passed
and 7 skipped. The Phase 8 acceptance note records an earlier 961 passed and 7
skipped run; older Phase 6/7 documents record 791 passed and 7 skipped. See the
roadmap verification note for the distinction. No browser acceptance result is
recorded. The Phase 8 1,000-insertion p99 benchmark has not been completed.

## Remaining verification and known limits

- Perform manual browser acceptance for search modes, autocomplete, empty query,
  loading transitions, retry, and console/network errors.
- Build and verify semantic/hybrid requests against a compatible real LSA
  artifact; deterministic tests do not establish semantic relevance quality.
- The API has no offset/cursor pagination or metadata filters.
- Search result links are not question-detail routes because the API does not
  provide a Stack Exchange URL.
- The one-minute p99 dynamic-submission target and production memory/latency
  targets remain unverified.

See `../README.md` for frontend behavior and the repository root README for
complete setup and data preparation.
