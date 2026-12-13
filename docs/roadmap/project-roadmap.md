
# CodeAtlas — Project Roadmap

## 1. Project Overview

**Project Title:** Design and Implementation of a Scalable
Search Engine for Stack Exchange Knowledge

**Project Name:** CodeAtlas

**Tagline:** Navigate the World of Technical Knowledge

**Course:** CS-250 — Data Structures and Algorithms

**University:** NUST

**Class:** BESE-2025

**Semester:** Fall 2026

## 2. Project Goal

The goal of CodeAtlas is to develop a technical knowledge
search engine using Data Structures and Algorithms.

The system will process Stack Exchange data and provide:

- Efficient keyword-based searching.
- Relevance-based result ranking.
- Semantic search.
- Trie-based autocomplete.
- File-based indexing and barrel partitioning.
- Dynamic document addition.
- A professional web interface.

The core search and indexing algorithms will be implemented
by the project team.

## 3. Official Submission Milestones

| Milestone | Deadline | Expected Deliverable |
|---|---|---|
| Project Proposal | 15 November 2026 | Proposal document |
| Core Indexing | 29 November 2026 | Lexicon, Forward Index and Inverted Index |
| Barrels | 6 December 2026 | Barrel implementation |
| Complete Project | 16 December 2026 | Complete source code and documentation |
| Presentation and Viva | 18 December 2026 | Demonstration and explanation |

## 4. Development Phases

### Phase 1 — Project Foundation

**Objective:** Establish the development environment,
repository structure and initial backend.

**Tasks:**
- Create the GitHub repository.
- Establish the project directory structure.
- Configure Git and .gitignore.
- Set up the Python virtual environment.
- Install backend dependencies.
- Initialize the FastAPI application.
- Define the Document data model.
- Establish architecture and roadmap documentation.

**Deliverables:**
- Organized repository.
- Working Python environment.
- Running FastAPI application.
- Initial Document model.
- Architecture documentation.

**Completion Criteria:**
- Backend starts successfully.
- Health-check endpoint works.
- Document objects can be created and tested.

### Phase 2 — Dataset Processing and Preprocessing

**Objective:** Convert the original Stack Exchange XML
dataset into clean, structured searchable documents.

**Tasks:**
- Read Posts.xml using lxml.
- Identify question records.
- Extract document IDs and titles.
- Extract and clean question bodies.
- Remove HTML markup while preserving useful text.
- Extract and normalize tags.
- Extract available metadata.
- Tokenize and normalize text.
- Handle punctuation and stop words where appropriate.
- Validate processed documents.
- Save processed data in suitable files.

**Deliverables:**
- XML parser.
- HTML cleaning module.
- Text normalization pipeline.
- Processed document collection.
- Dataset validation report.

**Completion Criteria:**
- Documents are extracted correctly.
- Invalid and incomplete records are handled.
- Document IDs remain unique.
- Dataset size and document-length requirements
  are rechecked after preprocessing.

**Phase Status:** Implemented and verified against the full dataset.
The full run processed 50,083 question documents, and both
Phase 2 document-count and length measurements were recorded.
The existing tokenizer median is 130 tokens and the additional
whitespace-based median is 124 words; the instructor's intended
word-count definition requires confirmation.

### Phase 3 — Core Indexing Structures

**Objective:** Implement the three foundational indexing
structures required by the project.

**Tasks:**

#### 3.1 Lexicon
- Extract unique terms.
- Assign each term a unique term ID.
- Support efficient term lookup.
- Store the lexicon in files.

#### 3.2 Forward Index
- Map each document to its terms.
- Preserve field-specific term frequencies. Token positions are not stored in
  the current Phase 3 structures; positional postings may be considered later
  if phrase or proximity retrieval is required.
- Store the forward index in files.

#### 3.3 Inverted Index
- Map terms to documents containing those terms.
- Store posting information.
- Support efficient document retrieval.
- Store the inverted index in files.

**Deliverables:**
- Lexicon implementation.
- Forward index implementation.
- Inverted index implementation.
- Index serialization and loading.
- Unit tests and sample index files.

**Completion Criteria:**
- All three structures work correctly.
- Term-to-document relationships are accurate.
- Indexes can be saved and loaded.
- Indexing data is not stored in a database.

**Phase Status:** Complete. Lexicon, Forward, and Inverted construction is
implemented in separate build scripts and verified against the full dataset.
The run processed 50,083 documents and 87,183 unique terms; the Forward Index
contains 4,232,033 term entries and the Inverted Index contains 4,232,033
postings. Exact cross-index validation and the Inverted save/load round trip
passed. The earlier combined indexing and preprocessing run had 200 passing
tests; the latest focused indexing run had 221 passing tests and excluded one
dataset-backed Lexicon test. These test scopes are distinguished in
`docs/phases/phase-03-indexing.md`.

The current indexes store field-specific term frequencies, not token
positions. Forward Index build and load retain the complete structure in
memory; no Forward-only peak RAM measurement is recorded. The measured Inverted
run working set is a separate observation and does not establish the project's
general RAM targets. Search and ranking were implemented in later phases;
positional retrieval remains unimplemented.

**Official Milestone:** 29 November 2026.

### Phase 4 — Index Partitioning Using Barrels

**Objective:** Divide the inverted index into smaller
partitions to improve index access and memory efficiency.

**Tasks:**
- Design a barrel partitioning strategy.
- Divide the inverted index into barrels.
- Store barrels in separate files.
- Implement barrel metadata.
- Identify relevant barrels for queries.
- Load only the required index partitions.
- Test retrieval across multiple barrels.

**Deliverables:**
- Barrel generation module.
- Barrel file structure.
- Barrel loading and selection logic.
- Retrieval tests.

**Completion Criteria:**
- Documents are partitioned correctly.
- Queries retrieve results across relevant barrels.
- Unnecessary barrels are not loaded.

**Phase Status:** Implemented and tested. Barrel metadata and storage are used
by keyword retrieval. Full-corpus build measurements are historical and do not
establish current production performance.

**Official Milestone:** 6 December 2026.

### Phase 5 — Keyword Search and Result Ranking

**Objective:** Implement query processing, document
retrieval and relevance-based ranking.

**Tasks:**
- Reuse the Phase 2 tokenizer to process queries.
- Resolve unique query terms and document frequencies through the Lexicon.
- Load only barrels containing resolved term IDs.
- Retrieve documents matching any known query term.
- Rank matches using weighted title, body, and tag TF-IDF.
- Hydrate ranked IDs from the processed document store.
- Orchestrate the keyword-search pipeline and expose it through FastAPI.
- Verify unit behavior and the real-data API workflow.

**Deliverables:**
- Query processor and Lexicon lookup.
- Barrel-backed candidate retriever and TF-IDF ranker.
- DocumentStore, result hydrator, SearchResult, and SearchService.
- `GET /api/search` endpoint.
- Search, ranking, API, and opt-in real-data integration tests.

**Completion Criteria:**
- Single- and multi-term keyword queries return matching candidates.
- Results are hydrated and deterministically ordered by score, then `doc_id`.
- The API validates query parameters and returns the documented response shape.
- Focused and real-data integration tests pass.

**Phase Status:** Complete for the implemented keyword-search scope. The
current ranker does not use document-length normalization or popularity/date
metadata; those remain unimplemented.

### Phase 6 — Semantic Search

**Objective:** Retrieve documents based on conceptual
similarity, not only exact keyword matches.

**Tasks:**
- Implement the corpus-fitted LSA embedding path and optional BGE/FastEmbed path.
- Implement embedding-based text representation and exact similarity retrieval.
- Integrate semantic retrieval and hybrid RRF ranking with the search API.
- Evaluate pretrained model behavior and representative-query relevance (not yet verified).

**Deliverables:**
- Embedding integration.
- Semantic similarity module.
- Semantic retrieval functionality.
- Evaluation report.

**Completion Criteria:**
- Semantic and hybrid modes are implemented and covered by deterministic tests.
- Real pretrained-model behavior and representative-query quality are evaluated.
- Confirm course policy for the optional BGE transformer model before relying on it.

### Phase 7 — Trie-Based Autocomplete

**Objective:** Provide fast query suggestions while users
enter search terms.

**Tasks:**
- Implement a Trie data structure.
- Insert relevant terms into the Trie.
- Support prefix-based lookup.
- Generate 3–5 suggestions.
- Optimize suggestion retrieval.
- Connect autocomplete to the backend API.

**Deliverables:**
- Trie implementation.
- Suggestion generation module.
- Autocomplete API endpoint.
- Performance tests.

**Completion Criteria:**
- Suggestions are relevant to the entered prefix.
- Autocomplete responds within 100 ms.

### Phase 8 — Dynamic Content Addition

**Phase Status:** Implemented. Structured JSON and plain-text JSON-envelope
submission, durable allocation, idempotency, duplicate handling, delta
generation publication, and recovery are implemented and covered by backend
tests. Browser submission UI is part of Phase 9. The 1,000-insertion p99
performance target remains unverified.

**Objective:** Allow new documents to be added without
rebuilding the entire search engine.

**Tasks:**
- Support JSON document input.
- Support plain-text document input.
- Support manual document entry.
- Validate new documents.
- Assign unique document IDs.
- Process newly added content.
- Update indexing structures.
- Handle index updates without blocking searches.
- Verify that newly added documents are searchable.

**Deliverables:**
- Document ingestion module.
- Validation logic.
- Incremental indexing functionality.
- Dynamic update tests.

**Completion Criteria:**
- New documents can be added successfully.
- Newly added documents become searchable.
- Index updates do not block ongoing searches.
- Indexing a new document completes within one minute.

### Phase 9 — Frontend Development and Integration

**Phase Status:** Implemented. The Next.js UI is connected to the FastAPI
keyword, semantic, hybrid, autocomplete, and document-submission APIs. Manual
browser acceptance remains unverified; see
`docs/phases/phase-09-frontend-integration.md`.

**Objective:** Build a professional user interface and
connect it to the search engine backend.

**Tasks:**
- Set up Next.js and TypeScript.
- Configure Tailwind CSS.
- Design the main search page.
- Implement the search input.
- Display ranked search results.
- Add autocomplete suggestions.
- Provide semantic search functionality.
- Create a document submission interface.
- Display document metadata.
- Integrate frontend components with FastAPI.
- Handle loading states and errors.

**Deliverables:**
- Responsive web interface.
- Search results interface.
- Autocomplete interface.
- Document submission interface.
- Frontend-backend integration.

**Completion Criteria:**
- Users can search through the interface.
- Results are displayed correctly.
- Autocomplete works.
- Dynamic document submission works.

### Phase 10 — Testing and Performance Optimization

**Objective:** Verify correctness, reliability and
performance against the instructor's requirements.

**Tasks:**
- Unit testing of individual modules.
- Integration testing.
- Search correctness testing.
- Ranking evaluation.
- Autocomplete latency testing.
- Dynamic indexing testing.
- Memory consumption measurement.
- Search response-time measurement.
- Identify bottlenecks.
- Optimize data structures and algorithms.

**Performance Targets:**

| Operation | Required Target |
|---|---|
| Single-word query | Under 500 ms |
| Five-word query | Under 1.5 seconds |
| Autocomplete | Under 100 ms |
| New document indexing | Within 1 minute |
| RAM below 100,000 documents | At most 2 GB |
| RAM above 100,000 documents | At most 4 GB |

**Deliverables:**
- Unit and integration test suites.
- Performance measurement results.
- Optimization report.
- Final test report.

**Completion Criteria:**
- Functional requirements pass testing.
- Performance targets are measured and evaluated.
- Known limitations are documented.

### Phase 11 — Deployment and Final Submission

**Objective:** Prepare the complete project for
demonstration, evaluation and final submission.

**Tasks:**
- Prepare production configuration.
- Deploy backend and frontend.
- Configure required environment variables.
- Verify deployed functionality.
- Update README.md.
- Complete technical documentation.
- Prepare final project report.
- Prepare presentation slides.
- Prepare demonstration scenarios.
- Review GitHub repository and commit history.

**Deliverables:**
- Deployed CodeAtlas application.
- Complete source code.
- Final technical documentation.
- Final project report.
- Presentation slides.
- Demonstration-ready application.

**Completion Criteria:**
- Application works in the deployment environment.
- Repository contains the required source code.
- Documentation reflects actual implementation.
- Demonstration scenarios are tested.

## 5. Requirements Traceability

| Instructor Requirement | Responsible Phase |
|---|---|
| Lexicon | Phase 3 |
| Forward Index | Phase 3 |
| Inverted Index | Phase 3 |
| File-based index storage | Phase 3 |
| Barrels | Phase 4 |
| Single-word search | Phase 5 |
| Multi-word search | Phase 5 |
| Relevance-based ranking | Phase 5 |
| Metadata-based ranking | Phase 5 |
| Semantic search | Phase 6 |
| Trie-based autocomplete | Phase 7 |
| 3–5 autocomplete suggestions | Phase 7 |
| Autocomplete under 100 ms | Phase 7, Phase 10 |
| Dynamic document addition | Phase 8 |
| JSON document input | Phase 8 |
| Plain-text document input | Phase 8 |
| Manual document input | Phase 8 |
| Non-blocking index updates | Phase 8 |
| New document indexing within 1 minute | Phase 8, Phase 10 |
| Professional user interface | Phase 9 |
| Search performance targets | Phase 10 |
| Memory consumption limits | Phase 10 |
| Deployment | Phase 11 |
| GitHub collaboration | All phases |

## 6. Development and Documentation Policy

Each phase will have its own documentation file.

A phase will only be marked complete after:
1. Implementation is finished.
2. Relevant tests are performed.
3. Expected behavior is verified.
4. Actual results are recorded.
5. Known limitations are documented.

Planned functionality must not be described as completed
functionality.


## 7. Current Project Status

| Phase | Status |
|---|---|
| Phase 1 — Foundation | Complete |
| Phase 2 — Preprocessing | Complete (100-word measurement interpretation pending) |
| Phase 3 — Core Indexing | Complete |
| Phase 4 — Barrels | Complete |
| Phase 5 — Search and Ranking | Complete (keyword-search scope) |
| Phase 6 — Semantic Search | Implemented and deterministically tested; real pretrained-model and real-data integration unverified |
| Phase 7 — Autocomplete | Implemented and deterministically tested; real-Lexicon performance unverified |
| Phase 8 — Dynamic Content | Implemented and deterministically/API tested; 1,000-insertion performance target unverified |
| Phase 9 — Frontend | Implemented and API integrated; browser acceptance unverified |
| Phase 10 — Testing | In progress; deterministic suite recorded, real-model quality and performance targets remain |
| Phase 11 — Deployment | Not Started |

## 8. Final Objective

The table above describes current implementation status. Deterministic tests do
not establish real-model quality, browser acceptance, or production
performance. The latest full-suite result recorded in the root README is 964
passed and 7 skipped. The Phase 8 contract records an earlier 961 passed and 7
skipped run; older Phase 6/7 records report 791 passed and 7 skipped. The
skipped tests are opt-in real-data integrations. Phase 9 browser acceptance,
the Phase 8 1,000-insertion benchmark, and Phase 11 deployment remain
unverified/not complete.

The final objective is to deliver CodeAtlas as a working,
efficient and documented technical knowledge search engine
that demonstrates the practical application of Data
Structures and Algorithms.
