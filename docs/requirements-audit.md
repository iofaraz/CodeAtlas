# Project requirements audit

Audit date: 2026-12-16. This review compares the project to
[`DSA Project Description SE16.pdf`](../DSA%20Project%20Description%20SE16.pdf),
checks the implementation and tests, and runs the configured full-corpus API.

## Feature alignment

| Requirement | Status | Evidence and remaining work |
|---|---|---|
| Lexicon, Forward Index, and Inverted Index | Implemented | File-backed formats and generation tests are present; dynamic operational state in SQLite does not store the base indexing structures. |
| Barrels | Implemented | Barrels partition the inverted index. Search now builds a bounded offset cache and reads only requested term records. |
| Single and multiword keyword search | Implemented | AND/intersection semantics require every unique normalized query term to resolve and match; unresolved and partial matches return no results. |
| Ranking | Implemented with limits | Title/body/tag frequency and field weights plus Stack Exchange score and view count contribute. Token-proximity and date weighting are not implemented; relevance quality has not been judged. |
| Semantic search | Implemented | Corpus-fitted LSA, cosine retrieval, and hybrid RRF run against the real local artifacts. Search components are warmed before requests. Relevance quality has not been evaluated by human judgments. |
| Autocomplete | Implemented | Trie startup warm-up, bounded prefix cache, five-result frontend request, and a 40 ms UI debounce. It meets the target in the sequential live check; parallel-load timings do not. |
| Dynamic additions | Implemented | Structured JSON, plain-text JSON envelope, local JSON/`.txt` browser import, and manual form entry are supported. Index construction is off the ASGI event loop. |
| Professional frontend | Manually verified | Typecheck, lint, production build, and API adapter tests passed; the user confirms browser acceptance and accessibility checks. No automated browser/axe-core report is claimed. |
| Attribution compliance | Partial; corpus refresh needed | Site is visibly identified; direct question links and server-rendered HTML anchors are implemented. Preprocessing now joins `Users.xml` and preserves direct profile URLs, but current processed records contain no names or profile URLs and 1,392 source questions lack numeric owner IDs. |
| Dataset size and text length | Documented from supplied audit | Generated audit reports 50,083 unique questions; title/body median 128 words, average 163.6 words, with all listed required question fields populated. Audit claims are separate from archive/license evidence. |
| Dataset archive and license provenance | Documented from supplied evidence | [Provenance notes](dataset-provenance.md) record the 2025-12-31 dump path, 2026-11-15 download, and supplied `license.txt` statement of dump-level CC BY-SA 4.0 plus historical contribution versions. |
| Incremental LSA vectors | Implemented and service-level regression-tested | The active fitted model transforms each new document once; cumulative vectors bind to the active content generation and semantic/hybrid retrieval tests pass without a corpus refit/build. This regression exercises `DocumentSubmissionService` and retrieval services, not the HTTP submission endpoint end to end. |

## Runtime diagnosis

The original failures came from several repeated full-data costs in the request
path rather than an invalid corpus artifact:

- **Keyword `/api/search`:** publisher construction revalidated and tokenized
  the 50,083-document base more than once, while candidate retrieval parsed and
  validated entire 1,000-term barrels. A query touching multiple barrels also
  churned the small full-barrel cache. The publisher and snapshot are now
  shared per resolved root; requests verify persisted base identity and rebuild
  only document offsets, and retrieval reads requested term records using
  cached offsets.
- **Semantic `/api/search`:** model/index initialization happened on first
  request, and coverage filtering copied the full embedding matrix for each
  request. The model and retriever are warmed once at startup; retrieval now
  scores the shared matrix and applies the coverage mask to scores afterward.
- **Hybrid `/api/search`:** it performed the same semantic initialization and
  keyword barrel work in one request, so it inherited both delays. Both
  services now share warmed process resources and the same targeted barrel
  reader.
- **`/api/autocomplete`:** eager completion ranking for every Trie node during
  initialization caused excessive work and memory for the corpus vocabulary.
  The Trie now builds bounded ranked-prefix entries on demand, while the Trie
  itself is built once at startup.

No missing artifact was repaired by rebuilding the corpus. Search, semantic,
Lexicon, barrel, and model files resolve from the configured CodeAtlas root.
The active runtime path is cached per resolved root. In this run, startup took
about 25 seconds; deployments need a readiness timeout that includes this cold
warm-up. No remaining exception was observed in the live logs after the fixes.

## Performance checks

Measured on this Windows machine with the local 50,083-document corpus after
application startup warm-up. These are single-run or short-run measurements,
not hardware-independent guarantees.

| Measure | Result | Assessment |
|---|---:|---|
| One-word keyword query (`graph`) | 318.7 ms live API; 86.3 ms median across eight warmed direct calls | Below 500 ms in the sequential check |
| Five-word keyword query | 281.6 ms live API; 279.5 ms median across eight warmed direct calls | Below 1.5 s in the sequential check |
| Semantic query after startup warm-up | 69.0 ms | Valid result set; first model/embedding load happens during startup |
| Hybrid query | 564.4 ms | Valid result set; no separate hybrid latency limit was stated |
| Autocomplete API | 22.5 ms | With 40 ms UI debounce, approximately 62.5 ms before browser rendering |
| Uvicorn process working set | 310.7 MiB | Below 2 GB for this corpus, with semantic data loaded |
| Startup | Approximately 25 s in this session | Startup now loads query artifacts so first requests stay within target; this is a deployment/readiness consideration |
| Eight concurrent requests | All returned valid HTTP 200; approximately 1.17–1.66 s each | Correct under tested concurrency, but per-request timing exceeds the autocomplete target under contention |
| New document indexing | 30 consecutive submissions against a disposable 50,083-document base: median 2.806 s, p95 8.660 s, max 8.891 s | All 30 succeeded; the 1,000-insertion p99 target remains unverified |
| Memory with over 100,000 documents | Not measured | No qualifying corpus is available |

The five-word query did not slow down relative to the one-word query in this
sample. A repeated submission benchmark was run with the updated
`scripts/benchmark_dynamic_submissions.py` on 2026-12-16. It used a 20-document
deterministic fixture for request checks, 30 warmed repetitions, 180 concurrent
search/autocomplete request pairs at six workers, and 30 insertions against a
disposable snapshot of the 50,083-document corpus. First-request search and
autocomplete measured 21.681 ms and 17.542 ms; warmed request-pair median/p95
was 55.666/216.162 ms; concurrent request-pair median/p95 was
220.430/742.468 ms. All request results and all 30 full-corpus insertions were
valid. Full-corpus insertion median/p95 was 2.806/8.660 s. The machine reported
Windows 11, four logical CPUs, 8,464,916,480 bytes of RAM, and Python 3.13.15.
The 30-insertion run does not establish the separate 1,000-insertion p99
requirement. No presentation deck/source file is present in this checkout, so
these verified results are recorded here rather than inventing or altering a
presentation artifact.

## Delivery and collaboration

- **Public deployment:** Missing. There is no configured cloud deployment or
  public URL. Deployment also depends on a prepared data volume and verified
  attribution. Publishing to a provider would require a selected host and
  credentials that are not available in this workspace. Attribution coverage for existing generated records also needs a corpus refresh before redistribution.
- **Git history:** The repository contains 163 commits and four recorded author
  identities, exceeding the numeric 20-commit minimum. The group roster is not
  present, so the history cannot be checked against every enrolled member or
  whether every commit is meaningful.
- **Proposal artifact:** No project proposal file or group-member roster was
  found in the repository. The README and roadmap contain the dataset and
  technology summary, but they are not a substitute if the proposal itself is
  a required submission.
- **Viva readiness:** The PDF expects students to understand and explain the
  algorithms. This code review cannot verify each member’s understanding.

## Verification

The backend suite previously reported **985 passed, 7 skipped** (78.89 seconds;
one third-party deprecation warning). The focused backend run for this audit
passed **134 tests**, including API route contracts, profile URL preprocessing,
and the service-level incremental LSA regression. Earlier, the system Python
could not collect the submission API module because FastAPI was missing; this
run used `backend/.venv`. Incremental LSA submission is still tested at service
level, not through the HTTP route. Frontend typecheck, lint, production build,
and API adapter tests passed; the current API adapter suite has **15 tests**.
The live `/api/search` endpoint returned HTTP 200 for keyword, semantic, and
hybrid requests; `/api/autocomplete` returned HTTP 200. All returned valid
results consecutively and in an eight-request concurrent batch. The user has
since manually verified browser acceptance and accessibility behavior; this is
manual evidence, not an automated browser test report.
