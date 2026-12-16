# Phase 9 — Frontend and FastAPI Integration

**Status: Implemented.** The Next.js frontend is integrated with the FastAPI
search, autocomplete, and document-submission APIs. Automated checks and
isolated HTTP submission workflows have been recorded. The user has manually
confirmed browser acceptance and accessibility behavior; no automated browser
or axe-core result is claimed.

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
  `body`, `tags`, optional `source`, source URL, author name/profile URL, and
  semantic coverage metadata when present.
  It does not invent votes, views, dates, or accepted-answer state.
- The UI handles loading, empty, API, network, and malformed-response states.
  It does not present unsupported metadata filters as backend features.
  Search results use offset pagination with ten results per page.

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
`npm run build`; the Node API adapter suite reported 15 passing tests. The
complete backend suite reported 985 passed and 7 skipped. An isolated-root live
HTTP workflow through the frontend adapter verified:

- structured JSON success (`201`), unchanged same-key replay (`200`), duplicate
  content (`200`), and plain-text JSON submission (`201`);
- same key with a different request (`409`) and invalid content (`422`);
- allowed local CORS preflight (`200`) and rejection of an unconfigured origin.

The skipped tests are opt-in real-data integrations. Earlier phase documents
contain historical suite counts from their respective verification dates.

Manual browser and accessibility acceptance has been confirmed by the user.
The isolated HTTP workflow and user report are separate from automated tests;
no browser automation report is recorded. Real-corpus semantic relevance and
the Phase 8 1,000-insertion p99 target remain unverified.

## Remaining gaps

- Verify semantic and hybrid behavior with compatible real corpus LSA
  artifacts; automated deterministic tests do not establish model quality.
- No question-detail URL or metadata filters are supplied
  by the current API, so the UI does not fabricate those behaviors.
