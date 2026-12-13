# Phase 9 — Frontend and FastAPI Integration

**Status: Implemented.** The Next.js frontend is integrated with the FastAPI
search, autocomplete, and document-submission APIs. Automated checks and
isolated HTTP submission workflows have been recorded. Manual browser
acceptance has not been verified; see the verification record below.

## Scope and structure

The frontend is in `frontend/` and uses Next.js 14 App Router, TypeScript, and
Tailwind CSS. `components/SearchApp.tsx` coordinates the landing, search, and
submission views. `lib/api.ts` is the typed HTTP adapter. The frontend's
`lib/search.ts` only tokenizes text for highlighting; it does not rank results
or supply search data.

## Search and autocomplete

- Keyword, semantic, and hybrid controls map to the corresponding `mode` on
  `GET /api/search?q=&limit=&mode=`.
- Suggestions use `GET /api/autocomplete?q=&limit=`. Abort signals prevent
  obsolete search and autocomplete results from replacing newer requests.
- The adapter validates response shapes and maps `doc_id`, `score`, `title`,
  `body`, `tags`, optional `source`, and available semantic coverage metadata.
  It does not invent votes, views, dates, or accepted-answer state.
- The UI handles loading, empty, API, network, and malformed-response states.
  It does not present unsupported metadata filters or offset/cursor pagination
  as backend features.

Search result values and semantic availability depend on the backend data root.
Semantic and hybrid requests require compatible LSA artifacts; missing or
incompatible artifacts produce an API error rather than mock results.

## Document submission

The submission UI accepts a structured JSON document for `POST /api/documents`
or a plain-text JSON envelope containing `title` and `text` for
`POST /api/documents/text`. It does not send multipart uploads or batch data.
The backend remains authoritative for validation and content limits.

The adapter includes an idempotency key and the component retains that key for
an unchanged retry. It shows indexed or duplicate success only after receiving
the backend receipt. Pending, validation, conflict, and server failures are
shown as distinct states. Retry behavior follows the error contract: pending or
recoverable operations can reuse the key; terminal failures may require a new
attempt/key. Successful responses offer return-to-search and search-by-title
actions.

## Configuration and prerequisites

- `NEXT_PUBLIC_API_BASE_URL` sets the public FastAPI origin; the local default
  is `http://localhost:8000`. It must not contain secrets.
- `CODEATLAS_CORS_ORIGINS` configures explicit allowed browser origins; the
  local frontend origins are allowed by default, and wildcard origins are
  rejected.
- `CODEATLAS_ROOT` selects the backend data root. It must contain compatible
  processed documents and indexes and is also where dynamic SQLite state and
  published generations are stored.
- Install frontend packages with `npm ci` from `frontend/`. Backend Python and
  dataset/index setup are documented in the root README.

A fresh checkout does not include the raw Stack Exchange dump or generated
corpus/indexes. Keyword mode requires processed documents, the Lexicon, and
barrels. Semantic and hybrid modes also require compatible LSA artifacts. The
API builds the autocomplete Trie from the Lexicon at runtime; a saved Trie is
optional.

## Verification record

The latest frontend checks passed `npm run typecheck`, `npm run lint`, and
`npm run build`; the Node API adapter suite reported 10 passing tests. The
backend API, configuration, CORS, and autocomplete API focused suite reported
54 passing tests. Pytest emitted a cache-directory permission warning, but the
suite passed. An earlier focused submission/CORS run reported 19 passing
tests. An isolated-root live HTTP workflow through the frontend adapter verified:

- structured JSON success (`201`), unchanged same-key replay (`200`), duplicate
  content (`200`), and plain-text JSON submission (`201`);
- same key with a different request (`409`) and invalid content (`422`);
- allowed local CORS preflight (`200`) and rejection of an unconfigured origin.

The latest full backend result recorded in the root README is 964 passed and 7
skipped. The Phase 8 contract records 961 passed and 7 skipped from its earlier
acceptance run; older Phase 6/7 notes record 791 passed and 7 skipped. These
are distinct historical runs, not one combined result. The skipped tests are
opt-in real-data integrations.

No browser-level acceptance result is recorded. The isolated HTTP workflow is
not a substitute for testing the rendered UI, keyboard interactions, browser
console, or actual browser network behavior. Real-corpus semantic relevance and
the Phase 8 1,000-insertion p99 target also remain unverified.

## Remaining gaps

- Complete and record browser acceptance across desktop and mobile layouts.
- Verify semantic and hybrid behavior with compatible real corpus LSA
  artifacts; automated deterministic tests do not establish model quality.
- No question-detail URL, metadata filters, or pagination cursor is supplied
  by the current API, so the UI does not fabricate those behaviors.
