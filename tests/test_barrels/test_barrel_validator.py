"""Tests for BarrelValidator."""

import copy

import pytest

from search_engine.indexing.barrels.barrel_validator import (
    BarrelError,
    BarrelValidationError,
    BarrelValidator,
)


def make_record(term_id=1, doc_ids=(10, 25)):
    postings = [
        {"doc_id": d, "title_tf": 1, "body_tf": 2, "tag_tf": 0} for d in doc_ids
    ]
    return {"term_id": term_id, "df": len(postings), "postings": postings}


@pytest.fixture
def validator():
    return BarrelValidator()


def test_valid_record_passes(validator):
    validator.validate_record(make_record())


def test_all_zero_tf_posting_rejected(validator):
    rec = make_record(doc_ids=(10,))
    rec["postings"][0].update(title_tf=0, body_tf=0, tag_tf=0)
    with pytest.raises(BarrelValidationError, match="at least one TF value"):
        validator.validate_record(rec)


@pytest.mark.parametrize("field", ["title_tf", "body_tf", "tag_tf"])
def test_each_tf_field_can_independently_be_nonzero(validator, field):
    rec = make_record(doc_ids=(10,))
    rec["postings"][0].update(title_tf=0, body_tf=0, tag_tf=0)
    rec["postings"][0][field] = 1
    validator.validate_record(rec)


def test_validate_record_does_not_mutate(validator):
    rec = make_record()
    snapshot = copy.deepcopy(rec)
    validator.validate_record(rec)
    assert rec == snapshot


@pytest.mark.parametrize("bad", [None, [], "x", 5])
def test_record_must_be_object(validator, bad):
    with pytest.raises(BarrelValidationError):
        validator.validate_record(bad)


@pytest.mark.parametrize("field", ["term_id", "df", "postings"])
def test_missing_term_fields(validator, field):
    rec = make_record()
    del rec[field]
    with pytest.raises(BarrelValidationError, match="missing"):
        validator.validate_record(rec)


@pytest.mark.parametrize("field", ["doc_id", "title_tf", "body_tf", "tag_tf"])
def test_missing_posting_fields(validator, field):
    rec = make_record()
    del rec["postings"][0][field]
    with pytest.raises(BarrelValidationError, match="missing"):
        validator.validate_record(rec)


def test_extra_fields_rejected(validator):
    rec = make_record()
    rec["x"] = 1
    with pytest.raises(BarrelValidationError, match="unexpected"):
        validator.validate_record(rec)
    rec = make_record()
    rec["postings"][1]["x"] = 1
    with pytest.raises(BarrelValidationError, match="unexpected"):
        validator.validate_record(rec)


def test_postings_must_be_nonempty_list(validator):
    rec = make_record()
    rec["postings"], rec["df"] = [], 0
    with pytest.raises(BarrelValidationError):
        validator.validate_record(rec)
    rec = make_record()
    rec["postings"] = "abc"
    with pytest.raises(BarrelValidationError):
        validator.validate_record(rec)


def test_posting_must_be_object(validator):
    rec = make_record()
    rec["postings"][0] = 5
    with pytest.raises(BarrelValidationError):
        validator.validate_record(rec)


@pytest.mark.parametrize("bad", [0, -1, 1.0, "1", True, None])
def test_bad_term_id(validator, bad):
    rec = make_record()
    rec["term_id"] = bad
    with pytest.raises(BarrelValidationError):
        validator.validate_record(rec)


@pytest.mark.parametrize("bad", [0, -1, 1.5, "1", True, None])
def test_bad_doc_id(validator, bad):
    rec = make_record()
    rec["postings"][0]["doc_id"] = bad
    with pytest.raises(BarrelValidationError):
        validator.validate_record(rec)


@pytest.mark.parametrize("bad", [-1, 1.5, "1", True, None])
def test_bad_tf(validator, bad):
    for field in ("title_tf", "body_tf", "tag_tf"):
        rec = make_record()
        rec["postings"][0][field] = bad
        with pytest.raises(BarrelValidationError):
            validator.validate_record(rec)


@pytest.mark.parametrize("bad_df", [0, 1, 3, -1, "2", 2.0, True, None])
def test_df_must_equal_posting_count(validator, bad_df):
    rec = make_record()  # two postings
    rec["df"] = bad_df
    with pytest.raises(BarrelValidationError):
        validator.validate_record(rec)


def test_duplicate_and_unordered_doc_ids(validator):
    with pytest.raises(BarrelValidationError, match="duplicate"):
        validator.validate_record(make_record(doc_ids=(3, 3)))
    with pytest.raises(BarrelValidationError, match="strictly increasing"):
        validator.validate_record(make_record(doc_ids=(5, 2)))


def test_error_hierarchy():
    assert issubclass(BarrelValidationError, BarrelError)
    assert issubclass(BarrelValidationError, ValueError)


def test_validate_records_streams_and_orders(validator):
    records = [make_record(1), make_record(4), make_record(9)]
    assert list(validator.validate_records(iter(records))) == records


def test_validate_records_duplicate_and_unordered_terms(validator):
    with pytest.raises(BarrelValidationError, match="duplicate term_id"):
        list(validator.validate_records([make_record(2), make_record(2)]))
    with pytest.raises(BarrelValidationError, match="strictly increasing"):
        list(validator.validate_records([make_record(5), make_record(3)]))


def test_validate_records_error_mentions_record_number(validator):
    bad = make_record(3)
    bad["df"] = 9
    with pytest.raises(BarrelValidationError, match="record 2"):
        list(validator.validate_records([make_record(1), bad]))


def test_summarize(validator):
    s = validator.summarize([make_record(2, (1, 2, 3)), make_record(8, (4,))])
    assert (s.term_count, s.posting_count, s.first_term_id, s.last_term_id) == (2, 4, 2, 8)


def test_summarize_empty_rejected(validator):
    with pytest.raises(BarrelValidationError):
        validator.summarize([])
