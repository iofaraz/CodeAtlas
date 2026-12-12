import json

import pytest

from search_engine.preprocessing.pipeline import document_to_dict, process_row
from search_engine.preprocessing.submission import (
    MAX_BODY_BYTES,
    MAX_REQUEST_BYTES,
    DocumentSubmission,
    SubmissionValidationError,
    parse_submission_json,
    preprocess_submission,
    validate_submission,
)


def test_valid_structured_submission_produces_canonical_document():
    submission = validate_submission(
        {
            "title": "  Parse a date  ",
            "body": "<p>Use Python &amp; datetime.</p>",
            "tags": ["Python", "date time"],
            "metadata": {
                "score": -2,
                "view_count": 4,
                "creation_date": "2026-12-12T10:15:00Z",
                "accepted_answer_id": 19,
            },
            "idempotency_key": "request-7",
        }
    )

    document = preprocess_submission(submission, doc_id=123)
    stored = document_to_dict(document)

    assert isinstance(submission, DocumentSubmission)
    assert stored["doc_id"] == 123
    assert stored["title"] == "Parse a date"
    assert stored["body"] == "Use Python & datetime."
    assert stored["tags"] == ["python", "date time"]
    assert stored["tag_tokens"] == ["python", "date time"]
    assert stored["score"] == -2
    assert stored["view_count"] == 4
    assert stored["accepted_answer_id"] == 19
    assert stored["creation_date"] == "2026-12-12T10:15:00Z"
    assert stored["normalized_title"] == "parse a date"
    assert stored["normalized_body"] == "use python & datetime."


def test_valid_plain_text_submission_maps_text_to_body():
    submission = validate_submission(
        {
            "title": "Plain text title",
            "text": "First line\nsecond line",
            "tags": ["Python"],
        },
        mode="text",
    )
    document = preprocess_submission(submission, doc_id=7)

    assert document.body == "First line second line"
    assert document.body_tokens == ["first", "line", "second", "line"]
    assert document.tags == ["python"]


def test_parse_submission_json_enforces_request_byte_limit():
    raw = json.dumps({"title": "T", "body": "x" * MAX_REQUEST_BYTES}).encode()
    with pytest.raises(SubmissionValidationError, match="request body exceeds"):
        parse_submission_json(raw)


@pytest.mark.parametrize(
    ("payload", "mode", "field"),
    [
        ({"title": 3, "body": "text"}, "structured", "title"),
        ({"title": "title", "body": None}, "structured", "body"),
        ({"title": "title", "body": "text", "tags": "python"}, "structured", "tags"),
        ({"title": "title", "body": "text", "metadata": []}, "structured", "metadata"),
        (
            {"title": "title", "body": "text", "metadata": {"score": True}},
            "structured",
            "metadata.score",
        ),
        (
            {"title": "title", "body": "text", "metadata": {"view_count": -1}},
            "structured",
            "metadata.view_count",
        ),
        (
            {"title": "title", "body": "text", "metadata": {"creation_date": "2026-01-01"}},
            "structured",
            "metadata.creation_date",
        ),
        ({"title": "title", "text": 4}, "text", "text"),
    ],
)
def test_invalid_field_types_and_metadata_are_rejected(payload, mode, field):
    with pytest.raises(SubmissionValidationError) as error:
        validate_submission(payload, mode=mode)
    assert error.value.field == field


def test_title_body_and_tag_limits_are_enforced():
    with pytest.raises(SubmissionValidationError, match="title must be at most"):
        validate_submission({"title": "t" * 301, "body": "body"})
    with pytest.raises(SubmissionValidationError, match="UTF-8 bytes"):
        validate_submission({"title": "title", "body": "é" * (MAX_BODY_BYTES // 2 + 1)})
    with pytest.raises(SubmissionValidationError, match="at most 20"):
        validate_submission({"title": "title", "body": "body", "tags": ["x"] * 21})
    with pytest.raises(SubmissionValidationError, match="at most 50"):
        validate_submission({"title": "title", "body": "body", "tags": ["x" * 51]})


def test_tags_are_normalized_and_normalization_duplicates_rejected():
    submission = validate_submission(
        {"title": "title", "body": "body", "tags": ["  Python ", "C++"]}
    )
    assert submission.tags == ("python", "c++")
    document = preprocess_submission(submission, doc_id=1)
    assert document.tags == ["python", "c++"]
    assert document.tag_tokens == ["python", "c++"]

    with pytest.raises(SubmissionValidationError, match="duplicate tag"):
        validate_submission(
            {"title": "title", "body": "body", "tags": ["Python", " python "]}
        )


@pytest.mark.parametrize(
    "field",
    [
        "doc_id",
        "title_tokens",
        "normalized_body",
        "term_id",
        "embeddings",
        "document_length",
        "generation_id",
    ],
)
def test_server_owned_fields_are_rejected(field):
    payload = {"title": "title", "body": "body", field: 1}
    with pytest.raises(SubmissionValidationError, match="server-owned"):
        validate_submission(payload)


def test_unknown_fields_are_rejected_at_top_level_and_in_metadata():
    with pytest.raises(SubmissionValidationError, match="unknown field 'custom'"):
        validate_submission({"title": "title", "body": "body", "custom": 1})
    with pytest.raises(SubmissionValidationError, match="metadata.custom"):
        validate_submission(
            {"title": "title", "body": "body", "metadata": {"custom": 1}}
        )


def test_empty_searchable_content_is_rejected_after_preprocessing():
    submission = validate_submission({"title": "!!!", "body": "!!!"})
    with pytest.raises(SubmissionValidationError, match="searchable title, body, or tag"):
        preprocess_submission(submission, doc_id=2)


def test_html_only_title_is_rejected_even_with_a_valid_body():
    submission = validate_submission(
        {"title": "<p><br></p>", "body": "This body is valid and searchable."}
    )
    with pytest.raises(SubmissionValidationError) as error:
        preprocess_submission(submission, doc_id=3)
    assert error.value.field == "title"
    assert "after cleaning and normalization" in str(error.value)


@pytest.mark.parametrize("body", ["", "<div></div>", "  <p> </p>  "])
def test_empty_body_is_rejected_even_when_title_is_searchable(body):
    submission = validate_submission(
        {"title": "A searchable title", "body": body}
    )
    with pytest.raises(SubmissionValidationError) as error:
        preprocess_submission(submission, doc_id=4)
    assert error.value.field == "body"
    assert "after cleaning and normalization" in str(error.value)


def test_nonempty_title_and_body_are_accepted():
    submission = validate_submission(
        {"title": "A searchable title", "body": "A non-empty body."}
    )
    document = preprocess_submission(submission, doc_id=5)
    assert document.title == "A searchable title"
    assert document.body == "A non-empty body."


def test_submission_preprocessing_matches_stack_exchange_pipeline_output():
    row = {
        "Id": "77",
        "PostTypeId": "1",
        "Title": "<p>Use C++</p>",
        "Body": "<p>Call <code>std::vector</code> &amp; normalize.</p>",
        "Tags": "<c++><python>",
        "Score": "3",
        "ViewCount": "12",
        "CreationDate": "2020-01-02T03:04:05Z",
        "AcceptedAnswerId": "81",
    }
    from_xml = process_row(row)
    from_submission = preprocess_submission(
        validate_submission(
            {
                "title": row["Title"],
                "body": row["Body"],
                "tags": ["c++", "python"],
                "metadata": {
                    "score": 3,
                    "view_count": 12,
                    "creation_date": row["CreationDate"],
                    "accepted_answer_id": 81,
                },
            }
        ),
        doc_id=77,
    )

    assert document_to_dict(from_submission) == document_to_dict(from_xml)


def test_submission_requires_server_assigned_positive_id():
    submission = validate_submission({"title": "title", "body": "body"})
    for doc_id in (0, -1, True, "12"):
        with pytest.raises(ValueError, match="positive integer"):
            preprocess_submission(submission, doc_id=doc_id)
