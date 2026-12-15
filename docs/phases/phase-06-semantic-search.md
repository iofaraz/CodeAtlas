# Phase 6 — Semantic Search

**Owner:** Rafay

**Status:** Semantic and hybrid modes are wired into `/api/search`; the separate semantic router is mounted in the FastAPI app. The configured real-corpus LSA artifacts and live API have been exercised. Startup loads and caches the model and embedding matrix before accepting traffic. Relevance quality and production-load performance remain unverified.

## 1. Objective and current behavior

Semantic mode retrieves by embedding similarity using corpus-fitted LSA. Hybrid mode combines keyword and semantic rankings using Reciprocal Rank Fusion (RRF).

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

Semantic runtime requirements are at `docs/requirements/requirements-semantic.txt` (NumPy and SciPy).

## 4. Data and implementation files

Semantic implementation is under `backend/search_engine/semantic/`. The build utility is `scripts/build_document_embeddings.py`; it accepts `documents` as its input path and builds corpus-fitted LSA embeddings. Embedding storage and metadata live under the configured `indexes/semantic` directory. The API uses the Phase 5 document store for result hydration.

The semantic requirements file lists NumPy and SciPy, used by LSA
(and already present in `requirements-test.txt`).

## 5. Verification and limitations

Semantic unit tests use deterministic test embeddings and isolated temporary artifacts. The historical full-suite result recorded when this phase report was prepared was **791 passed, 7 skipped**, including **32 passed** across the three API test modules. The skips are opt-in real-data integration tests. Later full-suite runs are recorded in the requirements audit and traceability matrix. Deterministic tests do not establish semantic relevance.

Human relevance evaluation, end-to-end load testing, and memory behavior above 100,000 documents remain unverified. See the requirements audit for this machine's LSA API and memory measurements.
