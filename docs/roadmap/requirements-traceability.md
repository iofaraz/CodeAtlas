
# CodeAtlas — Requirements Traceability Matrix

## 1. Purpose

This document tracks the instructor's requirements and
connects them to CodeAtlas implementation phases.

It will be updated throughout development to verify
that every required feature is implemented and tested.

## 2. Functional Requirements

| ID | Requirement | Phase | Verification |
|---|---|---|---|
| FR-01 | Lexicon implementation | 3 | Term lookup tests |
| FR-02 | Forward Index | 3 | Document-term mapping tests |
| FR-03 | Inverted Index | 3 | Term-document mapping tests |
| FR-04 | File-based index storage | 3 | Inspect saved index files |
| FR-05 | Barrel partitioning | 4 | Partition retrieval tests |
| FR-06 | Single-word search | 5 | Search test cases |
| FR-07 | Multi-word search | 5 | AND/intersection tests require all unique terms to resolve and match; partial and unresolved-term queries return no results |
| FR-08 | Relevance ranking | 5 | Weighted title/body/tag TF-IDF plus bounded metadata contribution; relevance evaluation remains pending |
| FR-09 | Metadata-based ranking | 5 | Stack Exchange score and view count affect keyword ranking; ranker and service/store regression tests |
| FR-10 | Semantic search | 6 | Deterministic retrieval tests; real-model quality evaluation remains pending |
| FR-11 | Trie autocomplete | 7 | Trie, service, and API tests |
| FR-12 | 3–5 suggestions | 7 | Frontend requests 5; endpoint permits 1–50; startup warms Trie and UI debounce is 40 ms |
| FR-13 | Dynamic document addition | 8 | Ingestion tests |
| FR-14 | JSON input | 8/9 | Structured API plus browser JSON file import; parser tests cover Stack Exchange and processed CodeAtlas records |
| FR-15 | Plain-text input | 8/9 | Text API plus browser `.txt` file import; text ingestion tests |
| FR-16 | Manual document input | 8/9 | Structured/text UI forms and API tests; user manually confirmed browser acceptance |
| FR-17 | Non-blocking index updates | 8 | Submission indexing is offloaded from the ASGI event loop; API regression test and generation concurrency tests |
| FR-18 | Professional frontend | 9 | Frontend build/type/lint and API adapter tests; user manually confirmed browser and accessibility acceptance; no automated browser audit claimed |
| FR-19 | Paginated search results | 9 | Ten-result UI pages with API offset/total contract; backend and frontend API tests |

## 3. Performance Requirements

| ID | Requirement | Target | Verification |
|---|---|---|---|
| PR-01 | Single-word search | Under 500 ms | 318.7 ms live API after startup warm-up; 86.3 ms median across direct warmed service calls |
| PR-02 | Five-word search | Under 1.5 seconds | 281.6 ms live API after startup warm-up; 279.5 ms median across direct warmed service calls |
| PR-03 | Autocomplete | Under 100 ms | 22.5 ms live API plus 40 ms UI debounce; parallel-load timing is higher |
| PR-04 | New document indexing | Within 1 minute | 30 service-level insertions against a disposable 50,083-document corpus: median 2.806 s, p95 8.660 s; 1,000-insertion p99 acceptance remains unverified |
| PR-05 | RAM below 100,000 documents | At most 2 GB | Uvicorn process working set measured at 310.7 MiB with 50,083 documents and semantic artifacts loaded |
| PR-06 | RAM above 100,000 documents | At most 4 GB | Not verified; no >100,000-document corpus is available |

## 4. Dataset Requirements

| ID | Requirement | Verification |
|---|---|---|
| DR-01 | At least 45,000 distinct documents | Count processed documents |
| DR-02 | Median document length at least 100 words | Processing report: 124 whitespace-separated words and 130 tokens; separately supplied dataset audit: 128-word title/body median. Both word medians exceed 100. |
| DR-03 | At least two metadata fields contribute to ranking | Community score and view count terms in ranker, with ranking and end-to-end wiring tests |

Phase 2 verification:
- DR-01: **Satisfied** - 50,083 distinct question documents were processed.
- DR-02: **Satisfied** - the processing report records a 124-word
  whitespace-separated median (130 tokens), and the separately supplied
  dataset audit reports a 128-word median. Both word-based measures exceed
  the 100-word threshold; the reports are distinct evidence and use their
  recorded calculations.
- DR-03: **Satisfied** - keyword ranking uses Stack Exchange community score
  and view count in addition to term frequency and field weights.

## 5. Development Requirements

| ID | Requirement | Verification |
|---|---|---|
| DEV-01 | Core algorithms implemented by the team | Code review |
| DEV-02 | Indexing structures stored in files | Inspect storage implementation |
| DEV-03 | GitHub version control | 163 commits and four recorded author identities; group roster is unavailable for membership matching |
| DEV-04 | Complete technical documentation | Architecture, contracts, phase reports, provenance, and this requirements audit; project proposal document is absent |
| DEV-05 | Deployment | Not complete: no public deployment or URL is configured |

## 6. Status Definitions

- Not Started: Work has not begun.
- In Progress: Implementation is underway.
- Implemented: Code has been written.
- Tested: Relevant tests have passed.
- Complete: Implementation, testing and documentation are complete.

## 7. Current Status

| Requirement Group | Status |
|---|---|
| Project foundation and repository | Complete |
| Backend environment and FastAPI | Complete |
| Initial Document model | Complete |
| Dataset processing | Complete |
| Core indexing structures | Complete; full-corpus build and cross-index verification passed |
| Search and ranking | Keyword metadata ranking implemented and tested; relevance-quality evaluation remains pending |
| Semantic search | Implemented and deterministically tested; real pretrained model, real-data integration, and quality remain unverified |
| Autocomplete | Implemented and deterministically tested; real-Lexicon performance remains unverified |
| Dynamic content addition | Implemented and deterministically/API tested; incremental LSA regression verified; 30 insertion samples measured, 1,000-insertion p99 target remains open |
| Frontend | Implemented with file import and API integration; browser/accessibility manually verified by the user; no automated browser report |
| Performance verification | Search/autocomplete concurrency and 30 full-corpus insertions measured at service level; 1,000-insertion p99 and >100k memory remain open |
| Dataset attribution | Archive and supplied license evidence documented; direct profile URLs and user-name joins are implemented for reprocessed data, but the current processed corpus has no author names/profile URLs and full attribution is pending |
| Deployment | Not Started; no public URL |

Only requirements that have been implemented and
verified should be marked Complete.

The latest recorded full-suite result is **985 passed, 7 skipped**. The skips
are opt-in real-data integration tests. The frontend adapter suite reports
15 passing tests; typecheck, lint, and production build passed. User-reported
manual browser/accessibility verification is separate from automated tests.
Latency and memory results are machine-specific and do not establish production
behavior or semantic relevance quality. See
[the complete requirements audit](../requirements-audit.md) for measurements
and remaining gaps.

## 8. Phase 3 Full-Dataset Verification

Measured results from the completed Phase 3 run:

| Measure | Result |
|---|---:|
| Documents | 50,083 |
| Unique Lexicon terms | 87,183 |
| Forward term entries | 4,232,033 |
| Inverted postings | 4,232,033 |
| Inverted construction | 19.2 seconds |
| Complete Inverted build and verification | 159.1 seconds |
| Inverted JSONL output | 218.84 MiB |
| Peak process working set | 1,007.5 MiB |
| Earlier combined indexing and preprocessing run | 200 passed in 11.81 seconds |
| Latest focused Lexicon/Forward/Inverted test run | 221 passed, 1 deselected |

These are measurements from one machine and run, not guarantees for other
environments. Exact Forward-to-Inverted consistency and the Inverted save/load
round trip passed. The focused run excluded the dataset-backed Lexicon
save/load test and did not include preprocessing tests. The earlier combined
test count refers to a separate run and scope.

Phase 3 stores field-specific term frequencies, not token positions. Positional
search is not implemented or claimed complete. Forward Index build/load retain
the complete structure in memory; no Forward-only peak RAM measurement was
recorded. The Inverted-run working set does not establish the general memory
targets listed above. These results also do not establish search latency.
