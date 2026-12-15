# CodeAtlas

CodeAtlas is a Stack Exchange question search engine with a Python/FastAPI
backend and a Next.js frontend. It preprocesses question records, builds
file-based indexes, and supports keyword, semantic, hybrid, and autocomplete
search. The backend also accepts individual JSON document submissions and
publishes immutable dynamic index generations.

## Implemented features

- XML preprocessing: extract question posts from `Posts.xml`, clean HTML,
  normalize tags, tokenize fields, and write UTF-8 JSONL documents.
- Indexing: build a sorted Lexicon, Forward Index, Inverted Index, and
  term-range barrels with metadata. These are generated files, not committed
  datasets.
- Keyword search: OR candidate retrieval from relevant barrels, weighted
  title/body/tag TF-IDF plus bounded community-score and view-count ranking,
  deterministic score/document-ID ordering, and document hydration.
- Semantic and hybrid search: corpus-fitted LSA is the default embedding
  method. Semantic retrieval uses exact cosine similarity; hybrid search uses
  Reciprocal Rank Fusion (RRF). A compatible semantic index is required for
  these modes. BGE/FastEmbed is an optional alternative.
- Autocomplete: a Lexicon-backed Trie ranks prefix matches by document
  frequency and then alphabetically. The service builds and caches the Trie at
  runtime; a persisted Trie is optional.
- Dynamic content: structured JSON and plain-text JSON envelopes are validated,
  assigned durable IDs, indexed into immutable delta generations, and made
  visible when the SQLite active-generation pointer is committed. The browser
  can import one JSON or `.txt` file or accept manual entry.
- Frontend: Next.js search UI connected to FastAPI for keyword, semantic, and
  hybrid search, autocomplete, and single-document submission.

The browser interface and backend submission implementation exist. Manual
browser acceptance has not been verified. The 1,000-insertion Phase 8
performance target, real-model relevance, deployment, and large-corpus memory
targets remain unverified. Dataset provenance and the attribution limitation
are documented in [dataset provenance](docs/dataset-provenance.md).

## Repository layout

```text
backend/app/                 FastAPI application and API routes
backend/search_engine/       preprocessing, indexing, retrieval, semantic, autocomplete
data/raw/                    local Stack Exchange XML input (not committed)
data/processed/              generated document JSONL and processing report
indexes/                     generated Lexicon, indexes, barrels, semantic data
models/                      optional BGE model assets
scripts/                     preprocessing, index-build, and benchmark commands
tests/                       unit, API, and opt-in real-data integration tests
docs/                        architecture, phase reports, roadmap, and contracts
frontend/                    Next.js application, API adapter, and tests
```

Raw data, processed documents, generated indexes, model assets, dynamic SQLite
state, and generated frontend build files are local artifacts ignored by Git.
The repository does not contain a runnable corpus or base indexes, so a fresh
clone is not ready to serve search until data is obtained and generated.

## Prerequisites and dependencies

- Python 3.13 is the version used for the recorded environment.
- Node.js 18.18+ and npm 9+ are required for the frontend.
- `requirements-test.txt` pins the tested backend/test packages and currently
  includes FastEmbed and `python-dotenv`. Uvicorn is installed separately
  below. There is no runtime-only Python requirements file yet.
- `docs/requirements/requirements-semantic.txt` lists NumPy and SciPy for LSA.
  BGE requires FastEmbed and model assets; `requirements-test.txt` includes
  FastEmbed, but ordinary requests do not download a model.

## Obtain and prepare the dataset

The project expects the Computer Science Stack Exchange `Posts.xml` file at
`data/raw/Posts.xml`. It is not included in this repository. Obtain a suitable
Computer Science site dump through the [Stack Exchange data dump instructions](https://meta.stackexchange.com/questions/419975/the-return-of-the-network-data-dump)
or the [community-maintained dump release index](https://meta.stackexchange.com/questions/224873/all-stack-exchange-data-dump-releases), then extract `Posts.xml` into
`data/raw/`. Access and release availability may vary. Follow the dataset's
attribution and license terms. The project does not include a meaningful sample
corpus; unit tests create their own temporary fixtures.

Create the ignored input directory in a fresh clone before placing the file:

```powershell
New-Item -ItemType Directory -Force data\raw | Out-Null
```

From the repository root in PowerShell, create the tested Python environment
and build the processed corpus and keyword indexes:

```powershell
python -m venv backend\.venv
backend\.venv\Scripts\python.exe -m pip install -r requirements-test.txt
backend\.venv\Scripts\python.exe -m pip install uvicorn==0.54.0
backend\.venv\Scripts\python.exe scripts/preprocess_dataset.py
backend\.venv\Scripts\python.exe scripts/build_lexicon.py
backend\.venv\Scripts\python.exe scripts/build_forward_index.py
backend\.venv\Scripts\python.exe scripts/build_inverted_index.py
backend\.venv\Scripts\python.exe scripts/build_barrels.py --barrel-capacity 1000
```

These commands require the input dump and local storage for the processed
documents and indexes. The full corpus is large; this repository does not claim
that setup is a lightweight or data-free clone operation.
`build_forward_index.py` expects 50,083 documents by default, matching the
recorded project dataset; if processing another dump version, pass its actual
count with the script's `--expected-docs` option.
Run this pipeline again only when preparing a new corpus or rebuilding its
base indexes; normal application startup does not preprocess or rebuild them.

### Semantic artifacts

Semantic and hybrid modes need compatible model and embedding artifacts under
`indexes/semantic`. They are not required for keyword search and are not
committed. Build the default corpus-fitted LSA artifacts after preprocessing:

```powershell
backend\.venv\Scripts\python.exe scripts/build_document_embeddings.py data/processed/documents.jsonl --method lsa --output indexes/semantic
```

The optional BGE path requires FastEmbed, model assets, and an explicit
`--download` when a download is intended. The configured corpus has a live LSA
API check, but no human relevance-quality evaluation. The API warms its
autocomplete Trie from the active Lexicon at startup; the following persisted
Trie build is optional:

```powershell
backend\.venv\Scripts\python.exe scripts/build_autocomplete.py --lexicon indexes/lexicon --output indexes/autocomplete/trie.jsonl
```

New dynamic documents become keyword- and autocomplete-visible at content
generation publication. They do not receive semantic vectors automatically.
After enough dynamic changes, an operator can build and publish a new full
corpus LSA generation with `scripts/build_lsa_refresh.py --publish`; omit
`--publish` to stage and validate without activating it. This is a separate,
potentially expensive administrative operation, not part of normal startup or
document submission. With the backend environment set to the intended data
root, publish with:

```powershell
backend\.venv\Scripts\python.exe scripts/build_lsa_refresh.py --publish
```

See [Phase 8 semantic refresh](docs/phases/phase-08-semantic-refresh.md).

## Local environment files

Create the backend and frontend local files from their examples only when they
do not already exist, so existing local settings are not overwritten:

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
if (-not (Test-Path frontend\.env.local)) { Copy-Item frontend\.env.example frontend\.env.local }
```

The backend explicitly loads the repository-root `.env` through
`python-dotenv`; values already set in the process environment take precedence.
`CODEATLAS_ROOT` is optional and defaults to the repository root. If set, it
must not be blank and must identify a prepared data root. The preprocessing
CLI uses the checkout's `data/raw` and `data/processed` paths; it does not
follow `CODEATLAS_ROOT`. The index builders accept their documented `--root`
arguments. `CODEATLAS_CORS_ORIGINS` is optional; when omitted, the two local
frontend origins in `.env.example` are used. Empty, malformed, and wildcard
origin settings are rejected.

Next.js uses its normal `.env.local` loading. `NEXT_PUBLIC_API_BASE_URL` is
optional and defaults to `http://localhost:8000`; it must be a valid HTTP(S)
origin without credentials, path, query, or fragment. Next.js loads this value
at dev/build startup, so restart the frontend after changing it. Never place
secrets in `NEXT_PUBLIC_*` variables.

## Run the application

From the repository root, ensure the local `.env` exists as above. The default
data root is the repository root. To use another complete prepared data root,
set `CODEATLAS_ROOT` in `.env` or the backend process environment. It must
contain matching processed documents and base indexes. For the default local
configuration, start the API with:

```powershell
backend\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --reload
```

In a second PowerShell terminal, install exactly from the frontend lockfile and
start Next.js:

```powershell
cd frontend
npm ci
npm run dev
```

The frontend runs at `http://localhost:3000`; the API defaults to
`http://localhost:8000`. Set `NEXT_PUBLIC_API_BASE_URL` in
`frontend/.env.local` if the API has another public origin. Change
`CODEATLAS_CORS_ORIGINS` in the root `.env` to include the frontend origin.

```dotenv
NEXT_PUBLIC_API_BASE_URL=http://localhost:8000
```

The frontend variable is bundled for browser use and must not contain secrets.
`CODEATLAS_CORS_ORIGINS` accepts comma-separated explicit trusted origins;
wildcard production CORS is rejected. Configuration files `.env` and
`frontend/.env.local` are ignored. Commit `.env.example` and
`frontend/.env.example`, never real local configuration.

## Try the application

In the browser at `http://localhost:3000`, submit a query in keyword mode. Use
the mode selector for semantic or hybrid search after generating the LSA
artifacts, and type a partial word to request autocomplete suggestions. Open
the document submission view to submit either one structured JSON document or
one plain-text document. Submission writes durable state and generation files
under `CODEATLAS_ROOT`; use a disposable prepared data root if you do not want
to change your normal local collection. Stop each server with `Ctrl+C` in its
PowerShell terminal.

## Data and runtime artifact requirements

| Artifact | Needed for | Lifecycle |
|---|---|---|
| `data/raw/Posts.xml` | Rebuilding the corpus | User obtains it; not committed |
| `data/processed/documents.jsonl` | Keyword search, indexing, semantic build, dynamic bootstrap | Rebuildable from the raw dump |
| Lexicon, Forward/ Inverted Indexes, barrels and barrel metadata | Keyword search and dynamic base validation | Rebuildable from processed documents |
| `indexes/semantic` LSA model and embeddings | Semantic and hybrid modes | Rebuildable; optional for keyword-only operation |
| Optional BGE model assets | BGE semantic mode only | Downloaded separately with explicit intent |
| Persisted autocomplete Trie | Not required by API | Optional; Trie is built from Lexicon at runtime |
| `state/dynamic-content.sqlite3` and WAL sidecars | Durable document IDs, idempotency, operation and active-generation state | Created at runtime and must be preserved with matching artifacts |
| `indexes/dynamic/` generation artifacts | Documents published through dynamic submission | Created at runtime; preserve alongside matching SQLite state |

Dynamic state is tied to its base corpus/index identity. Back up SQLite through
its online backup API or with writers quiesced, and keep it with the matching
immutable generation artifacts and base data. Do not copy only the main SQLite
file while WAL writers are active. See the Phase 8 contract before restoring or
moving a data root.

## API overview

- `GET /api/search?q=&limit=&offset=&mode=` serves keyword (default), semantic, and
  hybrid modes. Empty queries and invalid parameters return 422; unavailable
  semantic resources return 503. Results include `doc_id`, `score`, `title`,
  `body`, `tags`, and applicable source/semantic coverage metadata. Hybrid RRF
  scores are not comparable to keyword or cosine scores. `total` reports
  available matches and `offset` selects the page. Hybrid mode paginates its
  configured top-100 fusion candidate window.
- `GET /api/semantic-search?q=&limit=&offset=&mode=` is a compatibility route
  for semantic and hybrid requests.
- `GET /api/autocomplete?q=&limit=` returns a JSON `query` and `suggestions`
  list. Empty prefixes return an empty list; multi-token prefixes are not
  completed word-by-word.
- `POST /api/documents` accepts one structured JSON document;
  `POST /api/documents/text` accepts a JSON envelope with `title` and `text`.
  A committed new document returns indexed success, repeated content can return
  a duplicate response, and an idempotency replay returns its existing result.
  A request may return pending when publication is still in progress. Validation
  and idempotency conflicts use stable JSON error envelopes. These endpoints do
  not accept multipart uploads or batches. The browser reads one local JSON or
  plain-text file and submits its contents through the same JSON contracts.
- `/`, `/health`, and `/docs` provide health and interactive API documentation.

See [Phase 8](docs/phases/phase-08-dynamic-content-contract.md) for submission
limits, retry rules, publication, and recovery behavior.

## Tests and verification

Run backend tests from the repository root:

```powershell
backend\.venv\Scripts\python.exe -m pytest -q
```

The most recent full-suite result recorded in project documentation is
**985 passed, 7 skipped**. Earlier phase records report different historical
runs; they are identified as such. The skips are opt-in real-data integration
tests. Enabling them requires the generated full corpus and indexes:

```powershell
$env:CODEATLAS_RUN_INTEGRATION = "1"
backend\.venv\Scripts\python.exe -m pytest -q tests/integration
```

For frontend checks, run in `frontend/`:

```powershell
npm ci
npm run typecheck
npm run lint
npm run build
node --experimental-strip-types --test lib/api.test.ts
```

The Node API adapter test command requires Node 22.6+ with TypeScript strip
support. Automated API/component tests are not browser acceptance. Browser
acceptance and the 1,000-insertion p99 performance target remain unverified.

## Academic project

- Course: CS-250 — Data Structures and Algorithms
- University: NUST
- Class: BESE-2025
- Semester: Fall 2026

This repository does not assert a separate license for the project source.
