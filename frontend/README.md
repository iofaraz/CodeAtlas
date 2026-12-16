# CodeAtlas frontend

The frontend uses Next.js 14 App Router, TypeScript, and Tailwind CSS. It is a
browser UI backed by the FastAPI service; it does not use the earlier mock
search implementation. The repository root README explains how to obtain the
Stack Exchange dump, build backend data/index artifacts, and run both servers.
A fresh clone does not include the corpus or generated indexes.

## Prerequisites and startup

- Node.js 18.18+ and npm 9+.
- A running FastAPI backend and generated processed documents/keyword indexes.
- Compatible LSA artifacts are additionally required for semantic and hybrid
  requests; keyword search does not require them.

Install from the committed lockfile and start Next.js:

```powershell
cd frontend
npm ci
npm run dev
```

The frontend is served at `http://localhost:3000`. Start the API separately as
documented in the root README; its default origin is `http://localhost:8000`.

## Configuration

From the repository root, create `.env` and `frontend/.env.local` from the
examples if those local files do not already exist:

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
if (-not (Test-Path frontend\.env.local)) { Copy-Item frontend\.env.example frontend\.env.local }
```

The Python backend explicitly loads the repository-root `.env` using
`python-dotenv`; process-level environment settings take precedence. The
optional `CODEATLAS_ROOT` defaults to the repository root, and
`CODEATLAS_CORS_ORIGINS` defaults to the two local frontend origins. Empty or
invalid values fail validation. Next.js loads `.env.local` using its standard
environment-file behavior; no custom frontend dotenv loader is used.

Set `NEXT_PUBLIC_API_BASE_URL` in `frontend/.env.local` to the public FastAPI
origin if it differs from the default:

```dotenv
NEXT_PUBLIC_API_BASE_URL=http://localhost:8000
```

This value is exposed to browser JavaScript, so it must not contain secrets.
It must be an HTTP(S) origin without credentials or a path. An empty or invalid
value is rejected instead of silently falling back. Restart Next.js after
changing it. Set the backend's comma-separated
`CODEATLAS_CORS_ORIGINS` to explicit trusted origins when the default local
origins are not suitable. The API does not enable wildcard CORS.

Commit the two `.env.example` templates. Do not commit `.env`,
`frontend/.env.local`, or other real environment files. The templates contain
only public local defaults and no secrets or machine-specific data.

`CODEATLAS_ROOT` configures the backend data root. It must be the same root for
search, autocomplete, and submission, and contain mutually compatible corpus,
lexicon, and barrels. Dynamic SQLite runtime state is created and maintained
there; preserve it with its matching generation artifacts if submitted
documents must survive a move or restore. See the root README and Phase 8
contract for generated-artifact and backup details.

## API-backed behavior

- Search calls `GET /api/search?q=&limit=&offset=&mode=` for keyword, semantic, and
  hybrid modes. It maps the API's `doc_id`, `score`, `title`, `body`, `tags`,
  optional `source`, and semantic coverage into the display model. It does not
  invent votes, views, dates, or accepted-answer data.
- Autocomplete calls `GET /api/autocomplete?q=&limit=`. Stale search and
  suggestion requests are aborted; loading, empty, network, malformed-response,
  and API-error states are handled by the UI.
- Structured JSON submission sends one document to `POST /api/documents`.
  Plain-text submission sends a JSON envelope containing `title`, `text`, and
  optional tags to `POST /api/documents/text`. The UI can read one local JSON
  file (including Stack Exchange or processed CodeAtlas document records) or a
  `.txt` file in the browser and submit its converted contents through those
  same JSON endpoints. The API does not accept multipart requests or batches.
- Submission feedback follows backend responses: indexed, duplicate, pending,
  validation, conflict, and server error. Retry of an unchanged logical
  submission reuses its idempotency key; a terminal failed operation that
  requires a fresh attempt gets a new key. A success message is shown only after
  a confirmed backend receipt. Successful results offer return-to-search and
  search-by-title actions.
- Search displays 10 results per page and requests the corresponding API
  offset. Tag, accepted-answer, date, and popularity controls are not available
  as backend filters. Hybrid pagination covers the configured top-100 fusion
  candidate window.

## Structure

- `app/`: Next.js layout, page, metadata, and global styles.
- `components/SearchApp.tsx`: UI state and transitions between landing, search,
  and document submission.
- `components/`: search input, suggestions, mode controls, result rendering,
  loading/error/empty states, and submission form.
- `lib/api.ts`: typed HTTP adapter, response validation, mapping, and submission
  error classification.
- `lib/api.test.ts`: Node tests for adapter construction and response handling.
- `lib/search.ts`: query tokenization for client-side result highlighting only.
- `types/search.ts`: frontend search response/display types.

`exampleSearches.ts` contains example query prompts, not a sample search corpus.

## Checks

Run from `frontend/`:

```powershell
npm ci
npm run typecheck
npm run lint
npm run build
node --experimental-strip-types --test lib/api.test.ts
```

The adapter test command requires Node 22.6+ with TypeScript strip support.
The user has manually confirmed browser acceptance and accessibility testing;
no automated Playwright or axe-core report is claimed.
