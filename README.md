# CodeAtlas

CodeAtlas is a university Data Structures and Algorithms project that builds a
search engine over Computer Science Stack Exchange questions. Its implemented
backend includes XML preprocessing, a Lexicon, Forward and Inverted Indexes,
term-range barrels, weighted TF-IDF keyword search, optional semantic and
hybrid retrieval, Trie-based autocomplete, and a FastAPI API.

## Implemented scope

- Preprocesses question rows from `Posts.xml` into UTF-8 JSONL documents.
- Builds file-based Lexicon, Forward Index, Inverted Index, and barrel data.
- Searches with OR candidate retrieval and deterministic weighted TF-IDF ranking.
- Supports semantic retrieval and Reciprocal Rank Fusion when a semantic index
  and its matching model assets are available. LSA is the default build method;
  the BGE FastEmbed model is optional.
- Suggests Lexicon terms by prefix, ordered by document frequency and then
  alphabetically.
- Exposes the API through one FastAPI application and a Next.js frontend. The
  frontend calls the keyword, semantic, hybrid, and autocomplete endpoints.

Dynamic document ingestion is available through the backend API. A browser UI
for document submission, deployment, semantic relevance evaluation, and
production performance verification are not implemented or verified.

## Technology and dependencies

The backend is Python 3. The tested environment is Python 3.13.15 and includes
FastAPI, Uvicorn, lxml, NumPy, SciPy, pytest, and HTTPX. Preprocessing uses the
project's regex tokenizer; it does not use NLTK resources. FastEmbed is only
needed for the optional BGE embedding method. Dependency files are:

- `requirements-test.txt` for the tested API and test environment.
- `docs/requirements/requirements-semantic.txt` for optional semantic runtime
  dependencies, including FastEmbed.

The repository does not currently provide a separate general-purpose runtime
requirements file. Uvicorn 0.54.0 is the version in the tested backend
environment and is installed separately below to run the ASGI server.

## Repository layout

```text
backend/app/                 FastAPI application and routes
backend/search_engine/       preprocessing, indexing, search, semantic, autocomplete
data/raw/                    local Stack Exchange XML input
data/processed/              generated document JSONL and processing report
indexes/                     generated Lexicon, indexes, barrels, and semantic data
models/                      optional downloaded BGE model cache
scripts/                     preprocessing, index-build, and benchmark commands
tests/                       unit, API, and opt-in real-data integration tests
docs/                        phase reports, architecture, requirements, and roadmap
frontend/                    Next.js search interface and FastAPI API adapter
```

Raw dump files, processed documents, generated indexes, and model files are
local artifacts and are ignored by Git; the index `.gitkeep` files preserve
empty directories.

## Setup and run

From the repository root in PowerShell, create and populate the tested
environment:

```powershell
python -m venv backend\.venv
backend\.venv\Scripts\python.exe -m pip install -r requirements-test.txt
backend\.venv\Scripts\python.exe -m pip install uvicorn==0.54.0
```

With the processed data and keyword indexes available, run the API:

```powershell
backend\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --reload
```

In a second PowerShell terminal, run the frontend:

```powershell
cd frontend
npm install
npm run dev
```

The frontend defaults to `http://localhost:8000` for the API. Set
`NEXT_PUBLIC_API_BASE_URL` in `frontend/.env.local` to override it. The API
allows the local frontend origins by default; set `CODEATLAS_CORS_ORIGINS` to a
comma-separated list of trusted origins for another environment. Do not use
`*` for production origins.

The app uses the repository root by default. Set `CODEATLAS_ROOT` to use another
directory containing the expected `data/processed` and `indexes` paths. Search
services load their indexes lazily; semantic resources are only loaded on a
semantic or hybrid request.

## Reproduce data and indexes

The preprocessing script expects `data/raw/Posts.xml`:

```powershell
backend\.venv\Scripts\python.exe scripts/preprocess_dataset.py
backend\.venv\Scripts\python.exe scripts/build_lexicon.py
backend\.venv\Scripts\python.exe scripts/build_forward_index.py
backend\.venv\Scripts\python.exe scripts/build_inverted_index.py
backend\.venv\Scripts\python.exe scripts/build_barrels.py --barrel-capacity 1000
```

To persist an optional autocomplete Trie (the API itself builds and caches its
Trie from the Lexicon on first use):

```powershell
backend\.venv\Scripts\python.exe scripts/build_autocomplete.py --lexicon indexes/lexicon --output indexes/autocomplete/trie.jsonl
```

Semantic embeddings default to the corpus-fitted LSA method and do not require
a pretrained-model download:

```powershell
backend\.venv\Scripts\python.exe scripts/build_document_embeddings.py data/processed/documents.jsonl --method lsa --output indexes/semantic
```

The optional BGE method requires its model assets. The script only permits a
one-time download when `--download` is explicitly supplied. No pretrained-model
or real-corpus semantic API validation is claimed by the current test results.

## API

`GET /api/search` accepts `q`, positive integer `limit` (default `10`), and
`mode` (`keyword`, `semantic`, or `hybrid`; default `keyword`). Empty or
whitespace-only queries and invalid parameters return HTTP 422. Semantic
resource load failures return 503. Keyword responses contain `query`, `total`,
and `results`; each keyword result contains `doc_id`, `score`, `title`, `body`,
and `tags`. Semantic and hybrid results also include `source` (`semantic` or
`hybrid`). Hybrid scores are RRF scores and are not comparable to keyword or
cosine scores. The compatibility route `GET /api/semantic-search` accepts
`q`, positive `limit`, and `mode=semantic|hybrid`.

`GET /api/autocomplete` requires `q` (empty is allowed, maximum length 100) and
accepts `limit` from 1 to 50 (default `5`). Empty or whitespace prefixes return
an empty suggestion list; multi-token prefixes are not completed word by word.
The response is `{"query": "...", "suggestions": [...]}`. Invalid parameters
return 422, service load failures return 503, and unexpected lookup errors
return 500 with generic details.

Single-document submission is available through `POST /api/documents` for a
structured JSON object and `POST /api/documents/text` for a JSON envelope with
`title` and `text`. Both accept optional tags, metadata, and an
`idempotency_key`; see the Phase 8 dynamic-content contract for validation,
limits, retries, and response fields. The frontend sends JSON requests only; it
does not use multipart uploads.

The API also provides `/` and `/health`. Interactive API documentation is
available at `/docs` while the server is running.

## Tests and current verification

Run the repository suite from the root:

```powershell
backend\.venv\Scripts\python.exe -m pytest -q
```

The latest backend suite result is **964 passed, 7 skipped**. The seven skips
are opt-in full-data integration
tests; enable them with `CODEATLAS_RUN_INTEGRATION=1` when the generated corpus
and indexes are available. Deterministic tests do not establish pretrained
model quality, real-corpus semantic API integration, or production performance.

## Academic project

- Course: CS-250 — Data Structures and Algorithms
- University: NUST
- Class: BESE-2025
- Semester: Fall 2026

Dataset attribution and licensing information is kept with the Stack Exchange
data dump materials. This README does not assert a separate license for the
project source.
