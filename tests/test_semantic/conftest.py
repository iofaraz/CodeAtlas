import pytest

from backend.search_engine.query import QueryProcessor
from semantic_helpers import DOCUMENTS, DeterministicWordModel, write_jsonl


@pytest.fixture
def model():
    return DeterministicWordModel()


@pytest.fixture
def processor():
    return QueryProcessor()


@pytest.fixture
def documents_path(tmp_path):
    return write_jsonl(tmp_path / "documents.jsonl", DOCUMENTS)
