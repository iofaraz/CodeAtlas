"""Barrel record validation for CodeAtlas Phase 4.

Validates term records that follow the existing Phase 3 Inverted Index schema:

    {"term_id": int, "df": int,
     "postings": [{"doc_id": int, "title_tf": int, "body_tf": int, "tag_tf": int}, ...]}

The schema is strict: missing fields, extra fields, wrong types, wrong
ordering and a wrong ``df`` are all errors. Nothing is silently ignored.

This module also defines the barrel exception hierarchy so that
``barrel_storage`` can import it without a circular dependency:

    BarrelError
    ├── BarrelFileNotFoundError  (also a FileNotFoundError)
    ├── BarrelFormatError        (file is not valid JSONL; also a ValueError)
    ├── BarrelValidationError    (record breaks the schema; also a ValueError)
    └── BarrelWriteError         (I/O failure while writing)
"""

from collections import namedtuple


class BarrelError(Exception):
    """Base class for all barrel storage / validation errors."""


class BarrelFileNotFoundError(BarrelError, FileNotFoundError):
    """The requested barrel file does not exist (or is not a file)."""


class BarrelFormatError(BarrelError, ValueError):
    """A barrel file is not well-formed JSONL (bad JSON, blank line, bad encoding)."""


class BarrelValidationError(BarrelError, ValueError):
    """A record violates the Inverted Index schema or ordering rules."""


class BarrelWriteError(BarrelError):
    """Writing a barrel file failed."""


BarrelSummary = namedtuple(
    "BarrelSummary",
    ["term_count", "posting_count", "first_term_id", "last_term_id"],
)


def _is_int(value):
    """True for real ints only (``bool`` is rejected)."""
    return isinstance(value, int) and not isinstance(value, bool)


class BarrelValidator:
    """Stateless validator for barrel term records."""

    TERM_FIELDS = frozenset({"term_id", "df", "postings"})
    POSTING_FIELDS = frozenset({"doc_id", "title_tf", "body_tf", "tag_tf"})
    TF_FIELDS = ("title_tf", "body_tf", "tag_tf")

    MIN_TERM_ID = 1  # Lexicon term IDs are positive integers.
    MIN_DOC_ID = 1   # Phase 3 document IDs are positive integers.

    # ------------------------------------------------------------------ #
    # Single record
    # ------------------------------------------------------------------ #
    def validate_record(self, record, record_number=None):
        """Validate one term record in isolation.

        Args:
            record: the decoded term record.
            record_number: optional 1-based position, used only in messages.

        Returns:
            None.

        Raises:
            BarrelValidationError: on any schema violation, including
                duplicate / out-of-order posting doc IDs.
        """
        where = "record" if record_number is None else "record %d" % record_number

        if not isinstance(record, dict):
            raise BarrelValidationError(
                "%s: expected a JSON object, got %s" % (where, type(record).__name__)
            )

        keys = set(record.keys())
        missing = self.TERM_FIELDS - keys
        if missing:
            raise BarrelValidationError(
                "%s: missing required fields %s" % (where, sorted(missing))
            )
        extra = keys - self.TERM_FIELDS
        if extra:
            raise BarrelValidationError(
                "%s: unexpected fields %s" % (where, sorted(extra))
            )

        term_id = record["term_id"]
        if not _is_int(term_id) or term_id < self.MIN_TERM_ID:
            raise BarrelValidationError(
                "%s: term_id must be an integer >= %d, got %r"
                % (where, self.MIN_TERM_ID, term_id)
            )

        postings = record["postings"]
        if not isinstance(postings, list):
            raise BarrelValidationError(
                "%s (term_id=%d): postings must be a list" % (where, term_id)
            )
        if not postings:
            raise BarrelValidationError(
                "%s (term_id=%d): postings must not be empty" % (where, term_id)
            )

        df = record["df"]
        if not _is_int(df) or df < 0:
            raise BarrelValidationError(
                "%s (term_id=%d): df must be a non-negative integer, got %r"
                % (where, term_id, df)
            )
        if df != len(postings):
            raise BarrelValidationError(
                "%s (term_id=%d): df=%d does not match %d postings"
                % (where, term_id, df, len(postings))
            )

        previous_doc_id = None
        for index, posting in enumerate(postings):
            self._validate_posting(posting, where, term_id, index)
            doc_id = posting["doc_id"]
            if previous_doc_id is not None:
                if doc_id == previous_doc_id:
                    raise BarrelValidationError(
                        "%s (term_id=%d): duplicate doc_id %d in postings"
                        % (where, term_id, doc_id)
                    )
                if doc_id < previous_doc_id:
                    raise BarrelValidationError(
                        "%s (term_id=%d): doc_id %d follows %d; postings must be "
                        "strictly increasing" % (where, term_id, doc_id, previous_doc_id)
                    )
            previous_doc_id = doc_id

    def _validate_posting(self, posting, where, term_id, index):
        label = "%s (term_id=%d) posting %d" % (where, term_id, index)

        if not isinstance(posting, dict):
            raise BarrelValidationError(
                "%s: expected a JSON object, got %s" % (label, type(posting).__name__)
            )

        keys = set(posting.keys())
        missing = self.POSTING_FIELDS - keys
        if missing:
            raise BarrelValidationError(
                "%s: missing required fields %s" % (label, sorted(missing))
            )
        extra = keys - self.POSTING_FIELDS
        if extra:
            raise BarrelValidationError(
                "%s: unexpected fields %s" % (label, sorted(extra))
            )

        doc_id = posting["doc_id"]
        if not _is_int(doc_id) or doc_id < self.MIN_DOC_ID:
            raise BarrelValidationError(
                "%s: doc_id must be a positive integer (>= %d), got %r"
                % (label, self.MIN_DOC_ID, doc_id)
            )

        has_nonzero_tf = False
        for field in self.TF_FIELDS:
            value = posting[field]
            if not _is_int(value) or value < 0:
                raise BarrelValidationError(
                    "%s: %s must be a non-negative integer, got %r"
                    % (label, field, value)
                )
            has_nonzero_tf = has_nonzero_tf or value > 0

        if not has_nonzero_tf:
            raise BarrelValidationError(
                "%s: at least one TF value must be non-zero" % label
            )

    # ------------------------------------------------------------------ #
    # Record stream
    # ------------------------------------------------------------------ #
    def validate_records(self, records):
        """Lazily validate a stream of records, one at a time.

        Yields each record after it has passed ``validate_record`` and the
        strictly-increasing ``term_id`` check. Only the previous term_id is
        retained, so memory use is constant. Consuming the generator is what
        triggers validation.

        Raises:
            BarrelValidationError: on a bad record, a duplicate term_id or an
                out-of-order term_id.
        """
        previous_term_id = None
        for number, record in enumerate(records, start=1):
            self.validate_record(record, number)
            term_id = record["term_id"]
            if previous_term_id is not None:
                if term_id == previous_term_id:
                    raise BarrelValidationError(
                        "record %d: duplicate term_id %d" % (number, term_id)
                    )
                if term_id < previous_term_id:
                    raise BarrelValidationError(
                        "record %d: term_id %d follows %d; term IDs must be "
                        "strictly increasing" % (number, term_id, previous_term_id)
                    )
            previous_term_id = term_id
            yield record

    def summarize(self, records):
        """Fully consume and validate ``records``; return a ``BarrelSummary``.

        Raises:
            BarrelValidationError: if validation fails or the stream is empty.
        """
        term_count = 0
        posting_count = 0
        first_term_id = None
        last_term_id = None
        for record in self.validate_records(records):
            term_count += 1
            posting_count += len(record["postings"])
            if first_term_id is None:
                first_term_id = record["term_id"]
            last_term_id = record["term_id"]
        if term_count == 0:
            raise BarrelValidationError("barrel contains no term records")
        return BarrelSummary(term_count, posting_count, first_term_id, last_term_id)
