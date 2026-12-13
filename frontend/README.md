# CodeAtlas frontend

Next.js 14 (App Router), TypeScript, and Tailwind CSS. Search results and autocomplete are loaded from the FastAPI backend.

## Prerequisites and startup

- Node.js 18.18+ and npm 9+
- Python environment and generated CodeAtlas documents/indexes; see the repository root README

In one terminal, from the repository root, run the backend as described in the root README. In another terminal:

```powershell
cd frontend
npm install
npm run dev
```

The UI is served at `http://localhost:3000`; the backend defaults to `http://localhost:8000`.

## Configuration

Set `NEXT_PUBLIC_API_BASE_URL` in `frontend/.env.local` to the FastAPI origin, for example:

```dotenv
NEXT_PUBLIC_API_BASE_URL=http://localhost:8000
```

The same value is the default when the variable is omitted. Because this variable is exposed to browser code, it must contain only a public API origin and no secrets. Restart Next.js after changing it. Configure backend browser origins with the comma-separated `CODEATLAS_CORS_ORIGINS` environment variable; its local default is `http://localhost:3000,http://127.0.0.1:3000`.

## API calls and behavior

- Search uses `GET /api/search?q=&limit=&mode=` for `keyword`, `semantic`, and `hybrid`.
- Autocomplete uses `GET /api/autocomplete?q=&limit=`.
- Structured JSON submission uses `POST /api/documents`; plain-text submission sends a JSON envelope to `POST /api/documents/text`.
- The client adds an idempotency key and reuses it for retries of the same unchanged submission. A terminally failed operation requires a new key, as described by the backend response.
- Submission feedback distinguishes indexed, duplicate, pending, validation, conflict, and server-error responses. No multipart upload or batch import is sent.
- The adapter maps backend `doc_id`, `score`, `title`, `body`, `tags`, optional `source`, and optional `semantic_coverage`. It does not invent question metadata.
- Requests use abort signals so obsolete searches and autocomplete requests are ignored. API, malformed-response, and network errors are shown with retry for search; autocomplete reports suggestion errors in its popup.
- The API supports a result limit but no offset/cursor pagination, tag/answer filters, or metadata sorting. Those controls are not presented as working filters; the results view explains this limitation and shows at most the first 10 API results.

## Checks

```powershell
npm run typecheck
npm run lint
npm run build
```

The API adapter has lightweight Node tests in `lib/api.test.ts`; on Node 22.6+, run them with:

```powershell
node --experimental-strip-types --test lib/api.test.ts
```
