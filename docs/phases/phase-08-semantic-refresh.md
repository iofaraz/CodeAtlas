# Phase 8 — Semantic coverage and LSA refresh status

## Current serving behavior

The existing `indexes/semantic` artifacts are treated as the immutable `base`
semantic corpus. Their embedding metadata supplies the model name, model
version, dimension, checksum, text-preparation identifier, and document IDs.
`SemanticRetriever` verifies model compatibility and only scores non-zero
vectors. With a dynamic content snapshot, semantic retrieval hydrates through
that snapshot's document store and intersects vector IDs with the documents in
that generation.

Hybrid and semantic requests capture one generation snapshot and keep its
reader lease for retrieval, RRF, and hydration. During normal submission, the
active fitted model transforms the new document and an updated cumulative
vector artifact is published for that content generation. If vector
publication is pending or unavailable, hybrid results identify keyword-only
documents and report `semantic_coverage` with model identity, embedding
generation, active generation, covered count, and pending count. Fully covered
responses omit the optional metadata.

## Safe full-corpus build

Run:

```powershell
python scripts/build_lsa_refresh.py --root <CODEATLAS_ROOT>
```

The command holds a reader lease on one active generation, materializes that
generation's complete base-plus-delta documents, fits a new LSA model, writes
all embeddings, reloads and validates the model and embedding metadata, checks
document-ID coverage, and writes checksums and explicit coverage IDs. Output
is created in a new staging directory under `state/semantic-refresh` by
default. A failed build removes its temporary directory; it never overwrites
the current `indexes/semantic` files.

## Atomic publication

Builds remain staged by default. To build and publish in one explicit
administrative command, add `--publish`:

```powershell
python scripts/build_lsa_refresh.py --root <CODEATLAS_ROOT> --publish
```

The publisher validates the staged model, embedding checksums, dimensions,
coverage lists, and exact source-generation document IDs. It durably promotes
the complete artifact directory to
`indexes/dynamic/semantic-generations/<artifact-id>`, then uses one
`BEGIN IMMEDIATE` SQLite transaction to verify the source content generation
is still active and switch the active semantic reference. The SQLite pointer
is the sole visibility authority; the JSON refresh manifest is immutable
artifact metadata and is never consulted to select the active model.

Each search snapshot captures its content generation and semantic reference
in the same SQLite transaction and leases both artifacts. Semantic retrieval
loads the exact model and embedding directory from that reference, with an
in-process cache keyed by immutable artifact ID, model name, and version. A
missing or corrupt active artifact fails closed. Old references remain
available to leased readers and can be removed only after retirement, lease
expiry, and the configured retention period.

If a crash occurs before promotion, the staged directory remains unpublished.
If it occurs after promotion but before the SQLite pointer commit, recovery
can validate and resume the recorded intent; the artifact is still invisible.
After the pointer transaction commits, the new model is active. If content
publication advanced before that transaction, publication is rejected and
the full-corpus refresh must be rebuilt from the new generation.

Run recovery for recorded interrupted publications with:

```powershell
python scripts/build_lsa_refresh.py --root <CODEATLAS_ROOT> --recover
```

Recovery resumes only checksum-valid artifacts whose source content generation
is still active. Stale or corrupt intents are retired and remain invisible.

The manifest still records `publication_status: "pending"` as a property of
the staged build output. It is not updated after promotion; active publication
status lives only in SQLite.
