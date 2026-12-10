# CodeAtlas - Phase 4 Barrels

## 1. Phase Overview

Phase 4 divides the Phase 3 Inverted Index into smaller JSONL barrel files.
Each term belongs to a fixed term-ID range, so barrels can be loaded and
validated independently without changing the Inverted Index record structure.

For positive barrel capacity `K`, term ID `term_id` is assigned by:

```text
barrel_id = (term_id - 1) // barrel_capacity
```

Only nonempty barrels are generated. A term-ID range with no source records
does not produce an empty file or metadata entry; consequently, sparse barrel
IDs are valid. Metadata records each barrel's complete assigned range, not
just the first and last term IDs found in its file.

## 2. Architecture and Components

- `backend/search_engine/indexing/barrels/barrel_generator.py` provides
  `BarrelGenerator(source_index_path, output_directory, barrel_capacity)`.
  `generate()` streams the source, checks positive and strictly increasing
  term IDs, assigns records to ranges, coordinates storage and metadata, and
  returns final barrel paths in barrel-ID order.
- `backend/search_engine/indexing/barrels/barrel_storage.py` provides
  `BarrelStorage(output_directory)`. `write_barrel(barrel_id, records,
  overwrite=False)` consumes an iterable, validates and writes one nonempty
  barrel, and returns a `BarrelWriteResult` with its path, filename, term and
  posting counts, and first and last term IDs. A barrel can be read with
  `load_barrel(path)`, streamed with `iter_barrel(path)`, or checked with
  `validate_barrel(path)`. `load_barrels_for_terms(term_ids, metadata)` maps
  term IDs to barrel IDs, resolves filenames through metadata, and returns a
  mapping from each selected barrel ID to its validated records. It loads each
  selected barrel once and does not open unrelated barrel files.
- `backend/search_engine/indexing/barrels/barrel_validator.py` provides
  record and stream validation through `validate_record()`,
  `validate_records()`, and `summarize()`.
- `backend/search_engine/indexing/barrels/barrel_metadata.py` provides
  `BarrelMetadata(barrel_capacity)`, `add_barrel()`, `get_barrel_file()`,
  `save()`, and `load()`.
  It validates the metadata schema, entries, assigned ranges, duplicate IDs
  and filenames, totals, and barrel count.
- `backend/search_engine/indexing/barrels/__init__.py` re-exports the barrel
  components, public exceptions, and metadata constants.
- `scripts/build_barrels.py` is the repository-root CLI. It calls the
  existing generator and loads the resulting metadata for its summary; it
  does not implement partitioning or validation itself.

Barrels use five-digit minimum filenames, for example
`barrel_00000.jsonl` and `barrel_00001.jsonl`. Larger IDs are not truncated.
Each line preserves the Phase 3 record structure:

```json
{"term_id": 1, "df": 1, "postings": [{"doc_id": 101, "title_tf": 1, "body_tf": 0, "tag_tf": 0}]}
```

Metadata is saved as `barrel_metadata.json` and has this structure:

```json
{
  "format_version": 1,
  "partition_strategy": "term_id_range",
  "barrel_capacity": 1000,
  "total_terms": 1,
  "barrel_count": 1,
  "barrels": [
    {
      "barrel_id": 0,
      "start_term_id": 1,
      "end_term_id": 1000,
      "term_count": 1,
      "file": "barrel_00000.jsonl"
    }
  ]
}
```

For barrel ID `B` and capacity `K`, the metadata range is
`B * K + 1` through `(B + 1) * K`. `total_terms` is the sum of barrel term
counts, and `barrel_count` is the number of entries. Empty metadata is valid
for an empty source.

The validator rejects malformed or extra/missing record fields, invalid
integer values (including booleans), non-positive term or document IDs,
invalid DF/posting counts, empty postings, unordered or duplicate term and
document IDs, negative or all-zero TF values, and invalid posting schemas.
Metadata validation checks its declared ranges and aggregate counts. Range
membership for source records is assigned by the generator's partition
formula.

## 3. Generation Workflow

1. The generator opens the source Inverted Index as UTF-8 JSONL and reads it
   line by line. It reports malformed JSON and invalid source term IDs with
   source filename and line number.
2. The increasing term-ID stream is grouped by the partition formula. Each
   group is passed to `BarrelStorage.write_barrel()` as an iterator; the
   generator does not materialize the source index or a complete barrel.
3. Storage validates records as it consumes them and writes each nonempty
   barrel to a temporary file. After a successful write, the generator
   registers the returned barrel ID, term count, filename, and complete
   assigned range in `BarrelMetadata`.
4. The metadata is saved in a staging directory inside the output directory.
   Existing barrel files and metadata are backed up there before staged barrel
   files are promoted. Metadata is promoted last.
   A successful regeneration replaces the generated set, removing obsolete
   barrel files while leaving unrelated output-directory files untouched.
5. If promotion raises an exception, the generator removes newly promoted
   files and attempts to restore backups in reverse order. A successful
   generation or complete rollback cleans up staging. If rollback is
   incomplete, the staging directory and remaining backups are preserved and
   its path is included in the error diagnostic.

Individual file replacements use `os.replace`, and the generator provides
rollback for ordinary runtime failures. Promoting multiple barrels and
metadata is not one atomic filesystem transaction: a process or machine
failure during promotion can leave a partially promoted generation. This
workflow does not claim full crash-atomicity.

Memory use during generation is bounded by the current JSONL record and
posting list, storage/validation state, and metadata plus write results for
the barrels. The complete Inverted Index and the records of a full barrel are
not retained in memory by the generator.

## 4. Full-Dataset Results

The verified full-corpus generation used a barrel capacity of 1,000:

- Source terms: 87,183
- Generated barrels: 88
- Total postings: 4,232,033
- Barrels 0–86: 1,000 terms each
- Barrel 87: 183 terms
- Generation time: 20.60 seconds

Metadata and full-corpus integrity verification passed. All 87,183 term
records and 4,232,033 postings were validated. Assigned ranges were verified,
and generated records matched the source Inverted Index in order. The
generation time is an observation from this run, not a performance guarantee.

## 5. Testing

At the time of the Phase 4 report, the full-project test result was **474
passed in 14.48s**. This is a historical result, superseded by the current
repository-wide verification reported in the README and roadmap. Coverage
included the barrel generator, metadata, storage, validator, and CLI, as well
as the then-existing indexing and preprocessing components.

## 6. CLI Usage

From the repository root, build barrels with:

```powershell
python scripts/build_barrels.py --barrel-capacity 1000
```

`--barrel-capacity` is required and must be positive. The CLI also supports:

- `--root`: repository root; defaults to the root detected from the script.
- `--inverted-index`: optional source path; defaults to
  `<root>/indexes/inverted/inverted_index.jsonl`.
- `--output-directory`: optional output directory; defaults to
  `<root>/indexes/barrels`.

Explicit relative source and output paths are resolved relative to `--root`;
a relative `--root` is resolved from the current working directory. On
success, the CLI reports the source, output directory, capacity, term and
barrel counts, distribution from metadata, metadata path, and elapsed time.
The CLI returns nonzero for invalid input or generation failures and returns
130 when interrupted.

## 7. Limitations and Next Phase

At the end of Phase 4, file-based partitioning, metadata generation, and selective
barrel loading by term ID. It does not implement retrieval across loaded
records, query execution, ranking, or user-facing search. Those capabilities
were outside Phase 4 and were added in later phases; this is not a statement
that current search is absent.

## 8. Phase Outcome

The Phase 3 Inverted Index can be partitioned into validated, term-ID-range
barrels with metadata describing each complete assigned range. Streaming
generation, staging, promotion, rollback behavior, CLI reporting, and the
full-corpus integrity results are documented above. Retrieval, ranking, and
search were subsequent phases and are now described in the Phase 5 and Phase 6
reports.
