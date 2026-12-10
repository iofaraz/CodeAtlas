# Phase 6 — Semantic Search

**Owner:** Rafay

**Status:** implemented and unit-tested, adapted to the Phase 5 modules. Real-model run and API wiring are pending.

## 1. Objective

Retrieve conceptually related questions even when they share no words with the query, and combine this with keyword search.

## 2. Architecture

```
Build:  processed JSONL -\> title + tags + body -\> collapse whitespace -\> model -\> indexes/semantic/  
Query:  query -\> collapse whitespace -\> model -\> cosine against all vectors -\> top-k -\> read documents  
Hybrid: keyword ranking + semantic ranking -\> Reciprocal Rank Fusion
```

### Embedding model

| Item | Value |
| - | - |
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

Another model can be used by supplying any object with `name`, `version`, `dimension`, `embed\_documents()` and `embed\_query()`, then rebuilding.

## 3. Data structures

- `indexes/semantic/document\_embeddings.jsonl`: `\{"doc\_id": 101, "vector": \[...\]\}` per line.

- `indexes/semantic/embedding\_metadata.json`: format version, model name and version, dimension, count, SHA-256 of the vector file, text preparation version.

- In memory: a float32 matrix (N × 384, unit rows) and an int64 id array. This is intentionally materialized.

- Document store: `doc\_id -\> byte offset`; titles and bodies stay on disk.

## 4. Algorithms

- **Cosine similarity:** rows and query are scaled to unit length, so similarity is a dot product.

- **Candidate selection:** exact scan of every vector, O(N·d). No approximate index.

- **Top-k:** partition, then sort by score descending and `doc\_id` ascending.

- **Zero vectors** never match. NaN, infinity and wrong dimensions raise errors.

- **Missing data:** a document with no vector cannot be returned; a vector with no document is skipped with a warning.

- **RRF:** `score(d) = Σ 1 / (k + rank)`, `k = 60`, over the top 100 of each list (`rrf\_k`, `candidate\_depth`). Ties break by `doc\_id`.

- `QueryProcessor.process()` decides whether a query is empty, as in keyword search. The model itself receives the original sentence (whitespace collapsed), because keyword tokens lose meaning. Documents are prepared the same way. **Team agreement needed:** the spec expected shared normalization.

## 5. Public interfaces

```
SemanticRetriever(index, model, processor, documents).search(query, limit=10)  
HybridSearchService(keyword\_service, semantic\_retriever=None, rrf\_k=60,  
                    candidate\_depth=100).search(query, limit=10, mode="keyword")  
build\_document\_embeddings(documents\_path, output\_directory, model, batch\_size=32, progress=None)
```

Results are `SemanticSearchResult`, a subclass of the Phase 5 `SearchResult` that adds `source` (the Phase 5 class does not have it). Semantic `score` is cosine similarity; hybrid `score` is the RRF value. The two are not comparable with keyword scores.

## 6. File structure

```
backend/search\_engine/semantic/  
    embedding\_model.py  document\_embeddings.py  embedding\_storage.py  
    similarity.py  semantic\_retriever.py  hybrid\_search.py  document\_store.py  
scripts/build\_document\_embeddings.py  scripts/benchmark\_semantic.py  
tests/test\_semantic/  
requirements-semantic.txt
```

`hybrid\_search.py` and `document\_store.py` are additions to the proposed structure.

## 7. Testing

`python -m pytest tests/test\_semantic`

Tests use a deterministic word-hash model, temporary directories and no network. They check the mechanics, **not** semantic quality. They import the real Phase 5 modules.

One optional test checks the real model: set `CODEATLAS\_REAL\_MODEL` to the model cache folder.

## 8. Performance

Random 384-dimension vectors, Linux cloud container, 2 vCPU (Intel Xeon), 7 GB RAM, Python 3.13. 100 queries per size.

| Documents | Index load | Matrix | Similarity + top-10, median / p95 |
| - | - | - | - |
| 10,000 | 0.97 s | 15.4 MB | 0.6 / 0.7 ms |
| 100,000 | 9.77 s | 153.6 MB | 9.2 / 9.9 ms |


### Measured on the project data (LSA, 50,083 documents)

| Measure | Result |
| - | - |
| Build time | 75.2 s (the script's reported time) |
| Index load | 3.14 s |
| Vector matrix | 40.1 MB |
| Query embedding + similarity + top-10 | median 2.1 ms, p95 3.6 ms |


Query timings exclude reading document titles and bodies, and the API. Test machine (4c,8t, 16gbram)

These **exclude** model inference and reading documents. Real query latency, build speed and model memory are still to be measured:

```
python scripts/build\_document\_embeddings.py \<processed.jsonl\> --download  
python scripts/benchmark\_semantic.py
```

## 9. Limitations

- English model; text beyond 512 tokens does not affect the vector.

- Semantic mode has no relevance threshold, so it returns the nearest documents even when none are relevant.

- JSONL loading is slow at large sizes. A binary `.npy` cache would help.

- No incremental update: any corpus change needs a full rebuild.

- The exact model file revision is not pinned.

- Ranking quality has not been evaluated.

## 10. Integration instructions

1. Copy these folders into the repository. No existing Phase 2–5 file should be overwritten.

2. `pip install -r requirements-semantic.txt`; add `models/` and `indexes/semantic/` to `.gitignore`.

3. Phase 5 modules used: `search/models.py` (`SearchResult`), `query/query\_processor.py` (`QueryProcessor.process`), `search/search\_service.py` (`search(query, limit)`). Check that the service accepts a limit of 100.

4. Confirm the processed JSONL uses `doc\_id`, `title`, `body`, `tags` and holds the original text. If not, adapt `document\_store.py`.

5. Build the embeddings (section 8).

6. In the existing FastAPI app, create these once at start-up:

```
model = FastEmbedModel(cache\_dir="models")  
retriever = SemanticRetriever(load\_embeddings("indexes/semantic"), model,  
                              QueryProcessor(), JsonlDocumentStore(PROCESSED\_PATH))  
service = HybridSearchService(keyword\_search\_service, retriever)
```

The `/api/search` route then calls `service.search(q, limit, mode)`. Map `ValueError` to 400 and `SemanticUnavailableError` to 503. If loading fails (`ModelUnavailableError`, `EmbeddingStorageError`), pass no retriever so keyword search keeps working.

