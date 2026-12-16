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
`POST /api/documents/text`. It can read one JSON or `.txt` file locally in the
browser and submits the converted contents through these same endpoints; it
does not send multipart requests or support batches. The client reuses the
same idempotency key for retries of unchanged input and maps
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

Final verification for the backend runtime repair passed `npm run typecheck`,
`npm run lint`, and `npm run build`; the Node API adapter suite reported 15
passing tests. The complete backend suite previously reported 985 passed and 7 skipped.
These are automated checks, not browser acceptance. The skips are opt-in
real-data integrations.

Manual browser and accessibility acceptance has been confirmed by the user.
No automated Playwright or axe-core report is claimed. The benchmark includes
30 full-corpus insertions, but the Phase 8 1,000-insertion p99 acceptance test
has not been completed.

## Remaining verification and known limits

- Browser search modes, autocomplete, empty query, loading, retry, and
  accessibility behavior were manually accepted by the user; no browser
  automation report is available in the repository.
- Build and verify semantic/hybrid requests against a compatible real LSA
  artifact; deterministic tests do not establish semantic relevance quality.
- Search uses offset pagination; hybrid mode pages through its configured
  top-100 fusion candidate window. The API has no metadata filters.
- Question links use the source `Link` field or a canonical question URL for
  older corpus records. Author profile links are available only after processed
  records contain a valid source owner ID; current generated records predate
  that field.
- The one-minute p99 dynamic-submission target and production memory/latency
  targets remain unverified.

See `../README.md` for frontend behavior and the repository root README for
complete setup and data preparation.
