# Phase 8 — Dynamic Insertion Data Contract

**Status: Implemented and backend-tested.** This document preserves the original
design contract and adds the implementation record in Section 11. Statements
in earlier sections labeled proposed are historical design language; Section
11 and the API implementation are authoritative for current behavior. The
performance target remains unverified and this contract is not a deployment
guarantee.

## 1. Scope and existing behavior

At the time this contract was drafted, the existing preprocessing path converted
Stack Exchange question rows to a `Document`, cleaned HTML, tokenized
title/body, normalized tags and wrote a JSONL record. Serialized records have
`doc_id`, `title`, `body`, `tags`, source metadata (`score`, `view_count`,
`creation_date`, `accepted_answer_id`), token and normalized-text fields, and
length counts. The XML path uses its positive source post ID as `doc_id`.

The preimplementation baseline had no coordinated insertion API or durable ID
allocator. Current submission behavior, including the limits of its guarantees,
is recorded in Section 11.

The existing full document JSONL schema remains the canonical stored-document shape. The client-facing requests below are intentionally smaller: derived and internal fields are server-owned.

## 2. Submission formats

### 2.1 Common client fields

All formats represent one new document. Proposed common fields:

| Field | Required | Type and rule |
|---|---:|---|
| `title` | yes for JSON/manual; plain-text route rule below | String, trimmed; 1–300 Unicode code points, and non-empty after HTML cleaning and normalization |
| `body` | yes | String; non-empty after cleaning and normalization even when the title contains searchable content; maximum 100,000 UTF-8 bytes before cleaning |
| `tags` | no | Array of 0–20 strings, each 1–50 code points; case/spacing normalized by server; no duplicates after normalization |
| `metadata` | no | Object containing only `score` (integer, default 0), `view_count` (integer, default 0), `creation_date` (RFC 3339 string or omitted), and `accepted_answer_id` (positive integer or omitted) |
| `idempotency_key` | recommended for retrying clients | Opaque 1–128 character printable ASCII string, scoped to the authenticated/anonymous caller and retained for the documented idempotency window |

Proposed total request body maximum: **128 KiB**. Limits must be enforced at the HTTP boundary before parsing and repeated after decoding where relevant. Reject booleans for integer metadata. `score` may be negative; `view_count` must be non-negative. Reject unknown properties to catch clients accidentally sending internal fields.

The server applies the existing `clean_html`, `normalize_text`, and `tokenize` behavior and `parse_tags`-equivalent tag normalization. Both title and body must remain non-empty after HTML cleaning and normalization; a searchable title does not make an empty body valid. In addition, the processed title, body, or tags must produce at least one searchable token. The server creates all tokens, normalized fields, and length counters. No HTML sanitization or field default is inferred from untrusted derived values.

### 2.2 JSON document submission and file uploads

**Proposed API:** use one canonical structured endpoint, `POST /api/documents`, with `Content-Type: application/json`. “JSON upload” means the client sends one JSON request body; it is the same operation and schema as manual structured entry. Do not add a redundant `/api/documents/upload` endpoint.

This endpoint does not accept a `.json` file as multipart form data. A client that has a local `.json` file should parse/read it and send its single document object as the JSON request body. Reject `multipart/form-data`, `application/octet-stream`, missing content type, malformed JSON, arrays/batches, and non-object JSON with `415` for unsupported media type or `400` for malformed/incorrect JSON shape. Enforce the 128 KiB byte limit before parsing. Batch file import, if needed later, should have a separate contract with explicit all-or-nothing or partial-success behavior.

### 2.3 Plain-text submission

Proposed endpoint: `POST /api/documents/text`, `Content-Type: application/json`. This route accepts a JSON envelope containing plain-text content (the content itself is not markup or an uploaded file):

```json
{
  "title": "How do I parse a date?",
  "text": "I need to parse an ISO date string in Python...",
  "tags": ["python", "datetime"],
  "idempotency_key": "client-42-request-7"
}
```

`title` and `text` are required; `text` maps to the stored `body`. Optional `tags`, metadata, and idempotency follow the common rules. Requiring an explicit title avoids inventing truncation/title-generation behavior.

### 2.4 Manual structured entry / canonical JSON schema

The same `POST /api/documents` route accepts manual structured entry. Its body is the JSON document schema:

```json
{
  "title": "How do I parse a date?",
  "body": "I need to parse an ISO date string in Python...",
  "tags": ["python", "datetime"],
  "metadata": {
    "score": 0,
    "view_count": 0,
    "creation_date": "2026-12-12T10:15:00Z"
  },
  "idempotency_key": "client-42-request-7"
}
```

Both routes require exactly one JSON object and reject unknown properties. Malformed JSON and valid JSON arrays/scalars (including strings, numbers, booleans, and null) return `400`; a JSON object with invalid fields returns `422`. The text route accepts `title`, `text`, `tags`, `metadata`, and `idempotency_key`; the structured route accepts `title`, `body`, `tags`, `metadata`, and `idempotency_key`. Both require `application/json` (parameters such as `charset=utf-8` are allowed). `text` maps to stored `body`. A raw `text/plain` body and multipart upload are rejected with `415`; this keeps request validation consistent and avoids a third content encoding.

### 2.5 Forbidden client fields

Every endpoint rejects `doc_id`, `title_tokens`, `body_tokens`, `tag_tokens`, `normalized_title`, `normalized_body`, all length/count derivatives, term IDs/TFs, embeddings/vectors, generation IDs, and index metadata. These are computed or allocated by the service. Do not ignore forbidden fields silently.

## 3. IDs, retries, and duplicate policy

### 3.1 Positive integer IDs

**Allocation scope:** IDs are globally unique within one configured local CodeAtlas data root and across all processes that share that root's allocator database. The guarantee excludes independent deployments and multiple hosts with separate allocator databases. Sharing a SQLite file over a network filesystem is outside the supported scope.

**Storage:** Use Python standard-library `sqlite3`; no external dependency is required. Keep the database under the configured data root, for example `state/dynamic-content.sqlite3`, separate from generated index artifacts. Reserve IDs in durable SQLite transactions using `BEGIN IMMEDIATE` to serialize writers, a configured busy timeout, and an explicit durability policy (`synchronous=FULL` is proposed). If WAL mode is enabled, backups and recovery must correctly account for the database's `-wal` and `-shm` sidecar files; do not copy only the main database while writes may be active.

Keep `doc_id` positive and reserve `0` as invalid. On first bootstrap, validate the imported document inventory and initialize the sequence above its maximum valid ID. Store each reservation durably, not only a high-water mark, so imported-corpus reconciliation can detect exact collisions with any previously reserved ID. New reservations increase monotonically. Once a reservation transaction commits, that ID is burned permanently and is never reused after insertion failure, crash, restart, or recovery. Gaps are valid. A retry for the same operation uses its existing reservation, not a new one. Later corpus imports must pause writers and reject any imported ID colliding with a reservation; reconcile the maximum imported ID before resuming allocation.

Persist a bootstrap identity binding allocator state to the configured data root and imported corpus/base generation identity. If the allocator database is missing, corrupt, or inconsistent with this identity, fail closed. Never reconstruct the high-water mark solely from published documents or indexes: abandoned reservations may not appear in either.

### 3.2 Idempotency

Keep client idempotency distinct from the server's insertion `operation_id`. Scope client idempotency keys to caller identity (or a documented public namespace if the API is unauthenticated), and retain them for at least the existing proposed 24-hour minimum and longer than the client retry window. Store the scope/key, canonical request fingerprint, operation ID, allocated document ID, and terminal response/state durably in SQLite.

- Claim the operation key and reserve its document ID atomically in one `BEGIN IMMEDIATE` transaction. Concurrent requests with the same scoped key and fingerprint receive the same operation and reservation; they must not allocate a second ID.
- Same key and same canonical request while pending: return the same operation/`202` response and `operation_id`.
- Same key and same request after commit: replay the original success response and ID; do not allocate another ID.
- Same key with a different canonical request: `409 idempotency_key_reused`.
- Operation IDs are server-generated, stable identifiers for insertion attempts. A client idempotency key maps retries to that operation; it is not itself the operation ID. Term reservations are keyed by normalized term, so a retry or another operation encountering that term receives its original reserved term ID.
- A request without a client idempotency key is still protected by content deduplication. A retry without a key cannot be reliably associated with an earlier uncommitted operation; a new operation may reserve a new document ID, while the earlier committed reservation remains burned. Never replace the reservation of an already identified operation.

### 3.3 Duplicate content

Distinguish these cases:

1. **Duplicate ID:** client-supplied IDs are forbidden, so ordinary requests cannot cause one. Internal allocator collision or imported-corpus collision is an integrity error: do not commit; return `409 document_id_conflict` only when the service can safely attribute the conflict to a request, otherwise `503`/`500` and alert.
2. **Duplicate content:** compute SHA-256 over a versioned canonical representation after HTML cleanup and normalization: normalized title, normalized body, and sorted unique normalized tags, encoded as canonical UTF-8 JSON. Include the canonicalization version in the fingerprint key. Metadata is excluded. A uniqueness constraint over the fingerprint prevents concurrent duplicates.
3. On duplicate content, return `200` with the existing ID and `status: "duplicate"`; no new document, ID, DF, posting, Trie count, or embedding row is created. This is a successful idempotent outcome, but not a new insertion. Include `duplicate_of` or use the same `doc_id` field consistently.

If product requirements later need near-duplicate detection, that is a separate similarity policy; this contract only defines exact canonical duplicates.

## 4. Incremental index contract

### 4.1 Stable term IDs and frequency rules

Retain every existing **base** term ID and keep the base Lexicon immutable. Allocate new normalized terms append-only above a persistent term-ID high-water mark stored in SQLite. Reservation is inter-process serialized. A uniqueness constraint on normalized term makes concurrent reservations of the same term return the same ID; different terms receive distinct increasing IDs. A committed reservation is never reused. Aborted operations may leave gaps. Reserved but unpublished terms are allocator state only: they must not appear in searchable Lexicon lookups, autocomplete, or public generation artifacts until an insertion containing that term is published.

Do not weaken or repurpose the current base Lexicon format/validation. Its loader requires contiguous IDs beginning at 1 and lexicographic term ordering, while append-only dynamic IDs may have gaps and may not be in alphabetical order. Persist committed dynamic vocabulary in a separate, versioned **delta Lexicon** whose records are ordered by `term_id` and whose validator permits positive increasing IDs with gaps and terms in any alphabetical order. A committed dynamic-term record carries its assigned `term_id`, normalized `term`, and generation-visible positive document frequency. Keep a separate generation-scoped DF delta for existing base terms whose frequency increases; the combined reader reports base DF plus all published DF deltas for those terms. The allocator's private term-reservation table is distinct from both searchable records and published DF changes.

Expose one combined read interface over an immutable base Lexicon plus the generation's committed delta Lexicon and DF deltas, for example `get_term_id(term)`, `get_term(term_id)`, `get_document_frequency(term_id)`, and `iter_terms()`. Resolve base terms first; resolve dynamic terms through the committed delta; reserved-only entries are invisible. Term IDs are globally unique across both portions. Dynamic IDs begin above the maximum base ID and the durable term high-water mark, including reservations not yet visible in a generation. Autocomplete consumes this published combined view, never the allocator reservation table.

For each accepted new document:

- Count each normalized term separately in title, body, and tags to produce `title_tf`, `body_tf`, and `tag_tf`.
- Store exactly one Forward term entry per distinct term, sorted by term ID.
- Add exactly one Inverted posting per `(term_id, doc_id)`, with TF values identical to Forward.
- Increment Lexicon document frequency by **one per distinct term per new document**, regardless of repetitions or appearances across multiple fields.
- A term newly assigned for this document has DF 1. A document with no tokens still appears in the document inventory and Forward Index; it contributes no Inverted postings.

### 4.2 Base plus delta

Keep the current verified corpus artifacts as an immutable base generation. Append committed documents to a durable delta containing at minimum canonical processed document JSONL, Forward records, per-term postings, the generation's committed delta Lexicon, and DF deltas for touched base terms. Search resolves terms through the combined base-plus-delta interface and merges matching base postings with delta postings in ascending doc ID before ranking. The delta preserves base assignments and supports gaps and append-only term IDs. Within one term-reservation transaction, allocate unseen normalized terms in deterministic sorted order.

Do not regenerate all barrels per insertion. Existing base barrels remain immutable. The delta may initially be partitioned into small immutable posting segments (“delta barrels”) with separate metadata and a separate namespace from base barrel IDs/ranges; current barrel metadata cannot simply register a second file for an already-owned barrel ID/range. Insertion stages segments and publishes them through the active generation pointer. Compaction can later produce a new base and atomically replace the active generation. Compaction must preserve term IDs and document IDs.

The Forward Index is an authoritative document-term record, including empty-term documents; it must be stored in delta even where no Inverted posting exists. The document store must resolve IDs from both base and delta. Keyword ranking must use a generation-consistent total document count and DF values for the same base-plus-delta view.

## 5. Atomicity, lifecycle, and recovery

### 5.1 Allocator bootstrap and durable reservations

On first initialization only, pause writers; validate and scan the imported document inventory and base Lexicon; seed the document high-water mark above the maximum valid imported `doc_id` and the term high-water mark at the maximum base `term_id`; store the bootstrap identity and state schema version. Reject duplicate/invalid imported IDs, malformed base Lexicon state, or a bootstrap collision with any existing reservation. A later corpus import follows the reconciliation rule in Section 3.1. On ordinary restart, trust and validate the durable SQLite high-water marks and reservation tables; never lower them to visible artifact maxima.

The allocator database must be backed up using a SQLite-consistent mechanism (prefer the SQLite online backup API or a quiesced/checkpointed snapshot). In WAL mode include a consistent WAL state; copying only the main database file during active writes is not a valid backup. Restore allocator state together with the compatible base identity and generation artifacts. A restore is safe only if it preserves every reservation that may have been returned or externally observed. If a backup may predate such reservations and no independent durable high-water audit can prove a safe floor, fail closed rather than allocate IDs that might be reused.

### 5.2 Insertion and publication

An insertion is not visible merely because a file was appended. Reserve the operation's document ID durably before staging. Reserve unseen term IDs durably in the allocator; these reservations survive abort and remain private until a committed delta Lexicon record is published. Stage immutable artifacts for a complete generation, including documents, Forward records, postings/delta barrels, committed Lexicon delta, autocomplete state, semantic-generation reference, checksums, and operation metadata as applicable.

The **SQLite active-generation pointer is the single visibility commit point**. After all artifacts have been written, flushed, and validated, use one SQLite transaction to insert/validate the generation metadata, change the active-generation pointer, and mark the insertion operation as published with its reserved document ID. Configure and use the same SQLite durability policy as allocator reservations. Serialize generation publication with `BEGIN IMMEDIATE`, or compare the expected parent generation in the publication transaction and rebase/rebuild staged artifacts if another writer has already advanced it. Search reads the active generation once at request start and uses only artifacts referenced by that generation for the entire request. Retain old generation metadata and immutable artifacts until no reader can reference them and the configured retention period has elapsed.

```text
validate request and canonical content
      ↓
claim operation key + durably reserve document ID
      ↓
durably reserve unseen term IDs (reuse same-term reservations)
      ↓
stage immutable generation artifacts and checksums
      ↓
validate cross-index and generation metadata
      ↓
SQLite transaction: publish active generation + operation state (COMMIT)
      ↓
acknowledge; each reader captures that generation
```

### 5.3 Crash recovery

- **Crash before staging:** committed document/term reservations and operation identity remain durable. The document ID remains burned. On retry with the same operation key, resume or report that same operation and reuse its ID; never create a second reservation for it. If no client idempotency key was supplied, a new request may be a new operation and reserve a later ID.
- **Crash after staging but before SQLite publication:** staged artifacts are not visible because the active-generation pointer was not changed. On startup, compare operation and generation metadata with the active pointer. Verify staged checksums and invariants before resuming the same operation, or mark it failed and garbage-collect unreferenced artifacts. Keep every committed ID reservation burned, including reservations belonging to abandoned staging.
- **Crash after publication:** the SQLite transaction committed both the active pointer and operation publication state. On restart, load that generation and replay the same idempotent response if the request response was lost. Validate referenced artifacts against stored checksums and schemas before serving. If required artifacts are missing or corrupt, fail safely (unavailable/read-only and recovery from a compatible backup); do not silently fall back to a mixed generation or roll allocator state backward.

Retain generation ID, parent generation, schema/model versions, artifact paths, sizes/checksums, and publication operation IDs in SQLite. This metadata lets recovery distinguish incomplete staging from a committed but damaged generation. Reservations remain burned if publication fails.

### 5.4 Why a filesystem manifest is not the commit point

SQLite transactions cannot atomically commit a separate filesystem manifest: SQLite commit and `os.replace()` are operations in different transaction managers. A crash between them can leave the database and file naming different active generations. Atomic replacement protects one file from partial contents, but does not make its update atomic with SQLite or related artifact files. Therefore the SQLite generation pointer is canonical; any filesystem manifest must be a derived cache that can be regenerated, not an independent visibility authority. If a filesystem manifest must remain authoritative, the system needs a journal/reconciliation protocol and must accept that it is not a single atomic cross-resource commit.

### 5.5 Required allocator and recovery tests

Verify bootstrap above imported maxima; positive monotonic IDs; process-level concurrent document reservations; same-operation retry reuse; same-term concurrent reservation returning one ID; append-only IDs with gaps; reservation persistence after an injected failed insertion and process restart; imported-ID collision rejection; unpublished term invisibility; fail-closed handling of missing/corrupt/mismatched SQLite state; and recovery at each staging/publication crash point. Include WAL-aware backup/restore tests and verify a stale backup cannot cause reuse of a reservation that may have been returned.

## 6. Search visibility contract

**Selected proposal:** retain the current fitted LSA model and its embeddings for the existing corpus. A new document is synchronously searchable through keyword search and autocomplete after its generation commits. Its semantic visibility remains `pending` until a compatible full-corpus LSA refresh has fitted/published a new model and embeddings for the complete corpus. Do not claim that a newly inserted document has an LSA result before that refresh.

`status: "indexed"` means keyword and autocomplete visibility are ready, not semantic visibility. A duplicate response reports the existing record and does not claim a new insertion. Semantic refresh is a separate generation-level operation; once complete, publish the refreshed model and complete embedding set atomically and then mark semantic visibility ready for that generation.

| Search path | Visibility obligation at `indexed` |
|---|---|
| Keyword | New document, Lexicon IDs/DFs, and delta postings are in the committed generation and result hydration can load it. |
| Autocomplete | Every new term and its correct document frequency are in the committed generation’s Trie/overlay. A term already present gets its DF refreshed. |
| Semantic | Until full LSA refresh completes, new documents have no semantic vector and must not be returned or represented as semantically matched. The endpoint may serve results from the last complete LSA generation, but must identify its generation and report that semantic coverage is stale/pending. |
| Hybrid | Continue ranking with the available semantic base results and current keyword results, but mark the response `semantic_coverage: "pending_refresh"`. A newly inserted document may enter only from the keyword leg; identify it as `source: "keyword_only"` and do not assign it a semantic score or imply a semantic match. If the API cannot label per-result provenance reliably, return an explicit partial-coverage response or temporarily fall back to keyword mode with a clear response mode/status. Never describe the hybrid result set as semantically complete while refresh is pending. |

### LSA strategy decision

The repository’s LSA model learns vocabulary, IDF, and projection from the corpus and is immutable after fitting. It must **not** be treated as incrementally fit-capable. Its document vectors are meaningful in the coordinate space of that fitted model; a refit creates a different model version and requires compatible embeddings for every document.

| Strategy | New-document behavior | Advantages | Costs/constraints |
|---|---|---|---|
| **Selected: retain LSA and refresh the full corpus** | Keep new documents keyword/autocomplete searchable immediately. Schedule a complete LSA refit and regenerate embeddings for every document; atomically publish matching model and embedding artifacts. Semantic visibility becomes ready only after publication. | Preserves the current model family and corpus-fitted semantics; no mixed vector spaces. | Semantic delay can exceed one minute; all vectors change model version; requires full rebuild and atomic switch. Current code has no incremental LSA update. |
| Alternative considered: migrate to a fixed embedding model | Embed each new document in a stable pretrained model space and add its vector. | Could provide synchronous per-document semantic visibility after a deliberate complete migration. | Requires migration/rebuild of all existing embeddings to the same model/version and text preparation; current LSA vectors cannot be mixed with it. Not selected for this contract. |

The selected policy defers semantic visibility but does **not** defer keyword/autocomplete insertion success. Full LSA refresh is outside the per-document 60-second indexing path. Do not silently omit a document from semantic results without exposing the stale/pending generation state, return a synthetic zero vector, or mix incompatible model spaces.

## 7. Proposed API responses and errors

For a committed insertion (keyword and autocomplete are ready; semantic remains pending until full LSA refresh):

```json
{
  "operation_id": "insert-18-81234567",
  "doc_id": 81234567,
  "status": "indexed",
  "duplicate": false,
  "generation": 18,
  "search_visibility": {
    "keyword": "ready",
    "autocomplete": "ready",
    "semantic": "pending_full_lsa_refresh",
    "hybrid": "partial_keyword_and_stale_semantic"
  },
  "semantic_refresh": {
    "status": "pending",
    "refresh_operation_id": "lsa-refresh-18"
  }
}
```

Under this contract, `201` is appropriate after the SQLite active-generation pointer commits because keyword and autocomplete are ready. The insertion `operation_id` identifies this submission and is used for retry/recovery; `refresh_operation_id` identifies the separate full LSA refresh. `GET /api/document-operations/{operation_id}` may report insertion state, while refresh progress is associated with its refresh operation ID. The new document does not become semantically visible until the refresh generation commits. Hybrid responses while pending must set `semantic_coverage: "pending_refresh"`; newly inserted documents may appear as keyword-only with `source: "keyword_only"`, never as semantic matches.

Exact duplicate content:

```json
{
  "doc_id": 81234567,
  "status": "duplicate",
  "duplicate": true,
  "duplicate_of": 81234567,
  "generation": 18
}
```

Recommended status codes and stable error codes:

| HTTP | Error code | Meaning |
|---:|---|---|
| `201` | — | New record committed synchronously: SQLite active generation is updated and keyword/autocomplete visibility is ready; semantic visibility may remain pending under the selected LSA policy |
| `200` | — | Canonical duplicate returned; or successful idempotency replay |
| `202` | — | The insertion itself is durably accepted but keyword/autocomplete publication is still pending; includes operation ID. Do not use `202` merely because semantic LSA refresh is pending after an otherwise committed insertion. |
| `400` | `invalid_json` | Malformed JSON body |
| `409` | `idempotency_key_reused` | Same key submitted with a different canonical request |
| `409` | `document_id_conflict` | Internal allocation/import collision detected before commit |
| `413` | `request_too_large` | Body exceeds the byte limit |
| `415` | `unsupported_media_type` | Wrong content type |
| `422` | `validation_error` | Unknown/forbidden fields, invalid field values, or no searchable content |
| `503` | `index_unavailable` | No safe writable generation; an LSA refresh outage does not block keyword/autocomplete insertion under the selected policy |
| `503` | `index_commit_failed` | Staging/validation failed; prior generation remains active; retry policy depends on idempotency key |

Error bodies should use a stable shape, e.g. `{"error":{"code":"validation_error","message":"body must not be empty","field":"body"}}`. Avoid returning raw filesystem/model errors.

## 8. One-minute performance contract

Define the requirement as: **for a warm service, one valid single-document request with a body no larger than 100 KiB reaches its configured terminal visibility state within 60 seconds of server receipt**, measured through SQLite active-generation publication and a read-after-write probe for keyword and autocomplete (hybrid reports partial semantic coverage while LSA refresh is pending). Report p50, p95, p99, and maximum across at least 1,000 inserts at a stated concurrency and hardware profile; the hard acceptance threshold is p99 ≤ 60 seconds. Also record cold-start latency separately; startup/model download is not part of the insertion SLO and model downloads must never occur in a request.

Synchronous work: request parsing/validation, canonical preprocessing, duplicate/idempotency check, atomic permanent ID reservation, new-term allocation, TF calculation, durable document/Forward/posting/delta-Lexicon writes, consistency validation, autocomplete update, SQLite active-generation commit, and keyword/autocomplete visibility check. No embedding inference or LSA fitting is required for per-document insertion under the selected policy.

Deferred work: compaction/base barrel regeneration, cleanup of retired generations, analytics/report aggregation, and corpus-wide LSA refit plus re-embedding. Deferred semantic work means semantic visibility remains pending and cannot be advertised as ready. Full barrel regeneration and full-corpus LSA fitting must never run on the synchronous single-document path.

Measure time by stage (validation, dedupe/ID, preprocessing, durable artifact write, cross-index validation, SQLite publication, read-after-write) and include bytes and term counts. Benchmark cold and warm processes, maximum-size documents, concurrent inserts/searches, storage errors and retries. The repository does not currently demonstrate this latency; it is a proposed acceptance target, not an established result.

## 9. Decisions that were open during contract drafting

This list preserves design history. The implemented choices are described in
Section 11; the one-minute insertion target remains open as a performance
acceptance item, not as an implementation question.

1. Which compatible LSA refresh cadence and operational trigger should move semantic visibility from pending to ready?
2. Should `/api/search?mode=hybrid` return keyword-only new results with explicit provenance, or omit new documents until LSA refresh? The contract requires clear pending coverage and forbids semantic attribution either way.
3. Is the API authenticated, and what caller identity scopes client idempotency keys and duplicate visibility?
4. What corpus-import workflow will pause writers, detect exact collisions with burned reservations, and handle imports whose maximum ID is below the current allocator high-water mark?
5. Are the proposed content, tag, and request-size limits appropriate for the user interface and expected documents?
6. Is one-document JSON request submission sufficient, or is a separate batch/file-import contract required later?
7. Should SQLite use WAL or rollback-journal mode in deployment, and what local-filesystem and backup cadence can guarantee that every returned reservation is preserved (zero reservation RPO)?
8. What exact delta-Lexicon version/schema and combined-reader rollout are required while keeping the current base loader unchanged?
9. Is exact normalized content deduplication sufficient, and for how long should fingerprints be retained?
10. What insertion rate and concurrency should accompany the 60-second p99 target?

## 10. Contract acceptance checklist

- Existing IDs stay positive and unchanged; generated IDs are persistent and unique within one configured data root and its shared SQLite database, and committed reservations are never reused.
- Requests cannot provide IDs or derived indexing/embedding fields.
- Canonical duplicate detection and idempotency semantics are deterministic and race-safe.
- Existing term IDs stay fixed; TF and DF definitions match the Phase 3 contract.
- The complete base-plus-delta generation is the unit of publication and reader snapshot.
- SQLite active-generation publication is the visibility commit; crash recovery validates generation metadata and artifacts, not partial file presence.
- Response status accurately describes keyword, autocomplete, semantic, and hybrid visibility.

## 11. Implementation and acceptance record (2026-12-13)

The earlier sections preserve the proposed contract and rationale. Current code
implements `POST /api/documents` (structured JSON) and
`POST /api/documents/text` (JSON envelope with `text` mapped to body), persistent
SQLite allocation under `state/dynamic-content.sqlite3`, append-only dynamic
term IDs, exact canonical content deduplication, immutable delta generations,
and SQLite active-generation publication. `CODEATLAS_ROOT` selects the data
root when an explicit root is not passed. SQLite uses WAL and FULL synchronous
mode; the root must be on a local filesystem shared by the participating
processes. Network filesystems and independent roots are outside the guarantee.

Before creating dynamic state, bootstrap streams the processed document JSONL
and checks the stored title/body token sequences against the Phase 2 tokenizer,
checks normalized tag tokens against stored tags, and requires every searchable
term to exist in the base Lexicon. It accumulates one observed document
frequency per distinct term per document and requires the resulting vocabulary
and every DF to match the syntactically valid Phase 3 Lexicon exactly; DFs may
not exceed the corpus document count. Repeated tokens remain intact in each
document token sequence, preserving the Phase 3 per-field TF inputs. This uses
memory proportional to vocabulary plus the document-ID/fingerprint bookkeeping
already required by bootstrap, not the full corpus, and it does not rebuild
base indexes. Bootstrap does not cross-validate serialized Forward, Inverted,
or barrel artifacts against each other; that remains a separate base-index
integrity check and is deferred.

Search and autocomplete capture a published generation; reservations alone are
not searchable. Keyword and autocomplete become ready with generation commit.
New documents without vectors can enter hybrid results as `keyword_only`; no
synthetic semantic score is assigned. Full-corpus LSA refresh has a separate
build and atomic publication path documented in
`phase-08-semantic-refresh.md`.

For interrupted content publications, a submission retry resumes a
checksum-valid unpublished generation. If recorded staging/promoted artifacts
are missing or fail validation, recovery uses the current operation-worker
fencing token and one SQLite transaction to confirm the generation is still
unpublished, retire its intent, mark the operation failed, and remove only its
pending content-fingerprint claim. The active pointer is unchanged; document
and term reservations remain burned. If publication committed first, recovery
returns the published result and does not fail it. Stale-parent conflicts are
retired separately and the same pending operation is rebuilt against the new
parent. An expired worker cannot fail or publish after a replacement worker
takes over. Repeating recovery is idempotent. A terminally failed idempotency
key remains bound to its failed operation; clients that want a fresh attempt
must use a new key. `GenerationPublisher.recover(parent_loader)` remains a
read-only classifier for operator inspection, while retry performs the safe
resume/fail action. Semantic refresh recovery is available through
`python scripts/build_lsa_refresh.py --root <root> --recover`. These routines
classify/check recorded artifacts and only publish validated artifacts whose
parent/source remains current. Reservations survive failure and are not reused.
Take allocator backups through SQLite's online backup API or while writes are
quiesced; never copy only the main database while WAL writers are active.
Restore the database together with matching base identity and immutable
generation artifacts. A stale backup may lose burned reservations, so do not
resume writes unless reservation completeness is established.

The JSON API uses stable `{"error":{"code":...,"message":...}}` responses
for validation and service errors. The API does not expose a general operation
status endpoint or caller authentication; idempotency scope is therefore the
public namespace. Indexing failures are logged with the server-generated
operation ID, generation ID when available, a failure category, and whether
the operation remains pending or is terminal. Successful staged-generation
recovery is logged with operation and generation IDs. Logs do not include
submitted bodies, idempotency keys, or raw exception messages. Dependency
failures are logged by category. Operators should preserve server logs when
retrying/recovering; detailed filesystem or model errors are not sent to
clients.

At the time this Phase 8 acceptance record was written, the complete backend
test suite passed 961 tests with 7 skips, and process-level tests passed for concurrent distinct and
identical submissions, shared-term reservations, ID burn after process exit,
and a child process exiting immediately after content artifact promotion.
Recovery validated and resumed that promoted-but-invisible generation.
Existing tests also cover stale-parent rejection/rebase, semantic coverage,
atomic semantic switching, and old snapshot leases. The 1,000-submission
benchmark is provided by `scripts/benchmark_dynamic_submissions.py`. Run it
from the repository root with an empty directory outside the configured
CodeAtlas root, for example:

```powershell
backend\.venv\Scripts\python.exe scripts\benchmark_dynamic_submissions.py `
  --root "$env:TEMP\CodeAtlas-benchmark" --count 1000 --warmup 5 --body-bytes 256
```

The benchmark creates and retains a deterministic 20-document disposable
fixture, runs sequentially at concurrency 1, and refuses to use a non-empty
directory or the configured root. Warm-up runs are reported and excluded.
Each measured request has a deterministic unique searchable term verified
against the application's tokenizer and normalizer. The benchmark searches
that exact term and requires the returned document ID, then queries autocomplete
with that term and requires an exact suggestion match. Stage timings instrument
validation and preparation as executed by `service.submit()`, claim/document-ID
reservation, term-ID reservation, delta generation, and artifact
validation/publication. Submission latency reports `service.submit()` alone
for diagnosis. The acceptance latency starts immediately before `submit()` and
stops only after both actual keyword search and exact autocomplete visibility
checks succeed. p50, p95, p99, and maximum for acceptance are calculated from
that end-to-end visibility latency, with each metric's sample count reported.
Throughput covers the measured run including both probes. The output includes
hardware, OS, Python, SQLite, invocation, and concurrency details. Failures
are listed and cause a nonzero exit; the 1,000-submission target is reported
as passed only when at least 1,000 measured submissions succeed, none fail,
all pass both visibility checks, and end-to-end visibility p99 is at or below
60 seconds. No completed benchmark result is currently recorded, so the
60-second performance target remains unverified. The root README records a
later full-suite result of 964 passed and 7 skipped; the roadmap labels older
791/7 counts as historical. These are results from separate runs. SQLite backup/restore has
guidance but no automated
backup/restore acceptance test. These are remaining verification limits, not
guarantees.
- One-minute latency has a defined document limit, workload, measurement boundary, and percentile.
