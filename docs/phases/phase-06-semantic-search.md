# Phase 6 — Semantic Search

**Owner:** Rafay

**Status:** Semantic and hybrid modes are wired into `/api/search`; the separate semantic router is mounted in the existing FastAPI app. Deterministic tests cover retrieval mechanics. A real pretrained-model run and real-data API integration remain unverified. Model quality and production performance have not been verified.

## 1. Objective and current behavior

Semantic mode retrieves by embedding similarity. Hybrid mode combines keyword and semantic rankings using Reciprocal Rank Fusion (RRF). The embedding build script defaults to corpus-fitted LSA. BGE through FastEmbed is an optional build/runtime choice and its model files are not downloaded by ordinary requests.

```text
Documents → text preparation → selected embedding model → semantic index
Query → shared empty-query validation → embedding → exact cosine scan → top results
Keyword ranking + semantic ranking → RRF for hybrid mode
```

Document and query text use collapsed whitespace; document text is title, tags, then body. Query token processing is used to reject queries with no usable tokens, while the complete whitespace-normalized sentence is sent to the embedding model.

## 2. Retrieval and ranking

Semantic retrieval computes exact cosine similarity against the loaded vector matrix. It is a linear scan over the available vectors, not an approximate nearest-neighbor index. Results are ordered by similarity and then document ID. Hybrid ranking uses RRF with `k=60` and a candidate depth of 100 by default; its scores are rank-fusion values and are not comparable to keyword or cosine scores.

The loaded index metadata must match the selected query model and text-preparation version. A mismatch or missing resource makes semantic retrieval unavailable. This does not prevent keyword mode from serving requests.

## 3. API integration and lifecycle

The existing FastAPI app mounts `/api/search` and `/api/semantic-search` once. `/api/search` accepts `mode=keyword` (default), `mode=semantic`, or `mode=hybrid`. The compatibility `/api/semantic-search` endpoint accepts semantic or hybrid mode.

The semantic router imports model and index loaders only when a semantic request first needs them. It loads the semantic index and matching query model, builds the retriever, and caches it in application state. Loading failures return generic HTTP 503 responses. Keyword mode uses the shared keyword service and does not initialize semantic resources.

Semantic runtime requirements are at `docs/requirements/requirements-semantic.txt`. The default LSA path uses NumPy and SciPy. FastEmbed is needed only for the optional BGE model. The BGE build command requires explicit `--download` to fetch its model; no model download is performed as part of the documented deterministic test run.

## 4. Data and implementation files

Semantic implementation is under `backend/search_engine/semantic/`. The build utility is `scripts/build_document_embeddings.py`; it accepts `documents` as its input path, defaults to `--method lsa`, and can select `--method bge`. Embedding storage and metadata live under the configured `indexes/semantic` directory. The API uses the Phase 5 document store for result hydration.

The semantic requirements file lists NumPy and SciPy, used by the default LSA
path (and already present in `requirements-test.txt`). The optional BGE path
also needs FastEmbed. Install it separately if it is not already installed:

```powershell
backend\.venv\Scripts\python.exe -m pip install fastembed==0.9.1
```

For the optional BGE build, use the script's explicit `--download` option only when downloading model assets is intended. Do not run a full-corpus build as part of the deterministic test workflow.

## 5. Verification and limitations

Semantic unit tests use deterministic test embeddings and isolated temporary artifacts. The historical full-suite result recorded when this phase report was prepared was **791 passed, 7 skipped**, including **32 passed** across the three API test modules. The skips are opt-in real-data integration tests. The root README records a later full-suite run of 964 passed and 7 skipped; the Phase 8 acceptance record documents an intervening 961/7 run. These are separate historical runs. Deterministic tests do not establish semantic relevance.

The following remain unverified: inference with a real pretrained model, semantic API operation against the real corpus and generated index, semantic relevance/model quality, end-to-end performance, and production memory use. Historical timing figures elsewhere in earlier phase notes are not current verification evidence.
