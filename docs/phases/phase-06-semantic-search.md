# Phase 6 — Semantic Search

**Owner:** Rafay

**Status:** implemented and unit-tested, adapted to the Phase 5 modules. Real-model run and API wiring are pending.

## 1. Objective
Retrieve conceptually related questions even when they share no words with the query, and
combine this with keyword search.

## 2. Architecture
```text
Build:  processed JSONL -> title + tags + body -> collapse whitespace -> model -> indexes/semantic/
Query:  query -> collapse whitespace -> model -> cosine against all vectors -> top-k -> read documents
Hybrid: keyword ranking + semantic ranking -> Reciprocal Rank Fusion
```

### Embedding model
| Item | Value |
|---|---|
| Name / version | `BAAI/bge-small-en-v1.5` / `v1.5-qdrant-onnx-q` |
| Type | Pretrained transformer sentence encoder, English |
| Source | BAAI; quantized ONNX export `Qdrant/bge-small-en-v1.5-onnx-Q` |
| License | MIT |
| Dimensions | 384 |
| Tokenization | The model's own tokenizer, applied by `fastembed`; input truncated at 512 tokens |
| Query instruction | `Represent this sentence for searching relevant passages: ` (queries only) |
| Runtime | `fastembed==0.9.1` (ONNX Runtime, CPU, no PyTorch) and NumPy |
| Download size | about 0.07 GB (figure listed by fastembed) |
| Runtime memory | **not measured** |
| Offline | Yes after one download; query time uses local files only |
| Paid API | None |

**To confirm:** the instructor allows a pretrained model, and the team accepts the new dependency.

Another model can be used by supplying any object with `name`, `version`, `dimension`,
`embed_documents()` and `embed_query()`, then rebuilding.

## 3. Data structures
- `indexes/semantic/document_embeddings.jsonl`: `{"doc_id": 101, "vector": [...]}` per line.
- `indexes/semantic/embedding_metadata.json`: format version, model name and version,
  dimension, count, SHA-256 of the vector file, text preparation version.
- In memory: a float32 matrix (N × 384, unit rows) and an int64 id array. This is
  intentionally materialized.
- Document store: `doc_id -> byte offset`; titles and bodies stay on disk.

## 4. Algorithms
- **Cosine similarity:** rows and query are scaled to unit length, so similarity is a dot product.
- **Candidate selection:** exact scan of every vector, O(N·d). No approximate index.
- **Top-k:** partition, then sort by score descending and `doc_id` ascending.
- **Zero vectors** never match. NaN, infinity and wrong dimensions raise errors.
- **Missing data:** a document with no vector cannot be returned; a vector with no document
  is skipped with a warning.
- **RRF:** `score(d) = Σ 1 / (k + rank)`, `k = 60`, over the top 100 of each list
  (`rrf_k`, `candidate_depth`). Ties break by `doc_id`.
- `QueryProcessor.process()` decides whether a query is empty, as in keyword search. The model
  itself receives the original sentence (whitespace collapsed), because keyword tokens lose
  meaning. Documents are prepared the same way. **Team agreement needed:** the spec expected
  shared normalization.

## 5. Public interfaces
```python
SemanticRetriever(index, model, processor, documents).search(query, limit=10)
HybridSearchService(keyword_service, semantic_retriever=None, rrf_k=60,
                    candidate_depth=100).search(query, limit=10, mode="keyword")
build_document_embeddings(documents_path, output_directory, model, batch_size=32, progress=None)
```
Results are the shared `SearchResult`. Semantic `score` is cosine similarity; hybrid `score`
is the RRF value. The two are not comparable with keyword scores.

## 6. File structure
```text
backend/search_engine/semantic/
    embedding_model.py  document_embeddings.py  embedding_storage.py
    similarity.py  semantic_retriever.py  hybrid_search.py  document_store.py
scripts/build_document_embeddings.py  scripts/benchmark_semantic.py
tests/test_semantic/
requirements-semantic.txt
```
`hybrid_search.py` and `document_store.py` are additions to the proposed structure.

## 7. Testing
`python -m pytest tests/test_semantic`

Tests use a deterministic word-hash model, temporary directories and no network. They check
the mechanics, **not** semantic quality. They import the real Phase 5 modules.

One optional test checks the real model: set `CODEATLAS_REAL_MODEL` to the model cache folder.

## 8. Performance
Random 384-dimension vectors, Linux cloud container, 2 vCPU (Intel Xeon), 7 GB RAM,
Python 3.13. 100 queries per size.

| Documents | Index load | Matrix | Similarity + top-10, median / p95 |
|---|---|---|---|
| 10,000 | 0.97 s | 15.4 MB | 0.6 / 0.7 ms |
| 100,000 | 9.77 s | 153.6 MB | 9.2 / 9.9 ms |

These **exclude** model inference and reading documents. Real query latency, build speed and
model memory are still to be measured:
```text
python scripts/build_document_embeddings.py <processed.jsonl> --download
python scripts/benchmark_semantic.py
```

## 9. Limitations
- English model; text beyond 512 tokens does not affect the vector.
- Semantic mode has no relevance threshold, so it returns the nearest documents even when
  none are relevant.
- JSONL loading is slow at large sizes. A binary `.npy` cache would help.
- No incremental update: any corpus change needs a full rebuild.
- The exact model file revision is not pinned.
- Ranking quality has not been evaluated.

## 10. Integration instructions
1. Copy these folders into the repository. No existing Phase 2–5 file should be overwritten.
2. `pip install -r requirements-semantic.txt`; add `models/` and `indexes/semantic/` to `.gitignore`.
3. Phase 5 modules used: `search/models.py` (`SearchResult`), `query/query_processor.py`
   (`QueryProcessor.process`), `search/search_service.py` (`search(query, limit)`).
   Check that the service accepts a limit of 100.
4. Confirm the processed JSONL uses `doc_id`, `title`, `body`, `tags` and holds the original
   text. If not, adapt `document_store.py`.
5. Build the embeddings (section 8).
6. In the existing FastAPI app, create these once at start-up:
```python
model = FastEmbedModel(cache_dir="models")
retriever = SemanticRetriever(load_embeddings("indexes/semantic"), model,
                              QueryProcessor(), JsonlDocumentStore(PROCESSED_PATH))
service = HybridSearchService(keyword_search_service, retriever)
```
   The `/api/search` route then calls `service.search(q, limit, mode)`. Map `ValueError` to
   400 and `SemanticUnavailableError` to 503. If loading fails (`ModelUnavailableError`,
   `EmbeddingStorageError`), pass no retriever so keyword search keeps working.
