import math

import numpy as np
import pytest

from semantic_helpers import DOCUMENTS, write_jsonl
from search_engine.semantic.document_embeddings import build_document_embeddings
from search_engine.semantic.document_store import JsonlDocumentStore
from search_engine.semantic.embedding_storage import EmbeddingStorageError, load_embeddings
from search_engine.semantic.semantic_retriever import SemanticRetriever


@pytest.fixture
def index(documents_path, tmp_path, model):
    build_document_embeddings(documents_path, tmp_path / "out", model)
    return load_embeddings(tmp_path / "out")


@pytest.fixture
def retriever(index, documents_path, model, processor):
    return SemanticRetriever(index, model, processor, JsonlDocumentStore(documents_path))


def test_model_receives_the_whole_sentence(retriever, model):
    seen = []
    original = model.embed_query
    model.embed_query = lambda text: seen.append(text) or original(text)
    retriever.search("  How does  C++ work? ")
    assert seen == ["How does C++ work?"]


def test_ranked_results_follow_the_contract(retriever):
    results = retriever.search("binary   tree traversal")
    assert results[0].doc_id == 101
    assert results[0].title == "binary tree traversal"
    assert results[0].tags == ["tree"]
    assert {r.source for r in results} == {"semantic"}
    assert [r.score for r in results] == sorted((r.score for r in results), reverse=True)
    assert all(math.isfinite(r.score) for r in results)
    assert len({r.doc_id for r in results}) == len(results)


def test_limit(retriever):
    assert len(retriever.search("tree", limit=1)) == 1
    assert len(retriever.search("tree", limit=50)) == 3


@pytest.mark.parametrize("query", ["", "  \n\t "])
def test_empty_query(retriever, query):
    assert retriever.search(query) == []


@pytest.mark.parametrize("query, limit", [(None, 5), ("tree", 0), ("tree", -1), ("tree", True)])
def test_invalid_input(retriever, query, limit):
    with pytest.raises(ValueError):
        retriever.search(query, limit)


def test_zero_query_vector(retriever, model):
    model.embed_query = lambda text: np.zeros(model.dimension)
    assert retriever.search("tree") == []


def test_wrong_query_dimension(retriever, model):
    model.embed_query = lambda text: np.ones(3)
    with pytest.raises(ValueError):
        retriever.search("tree")


@pytest.mark.parametrize("attribute, value", [("name", "x"), ("version", "2"), ("dimension", 8)])
def test_incompatible_model(index, documents_path, model, processor, attribute, value):
    setattr(model, attribute, value)
    with pytest.raises(EmbeddingStorageError):
        SemanticRetriever(index, model, processor, JsonlDocumentStore(documents_path))


def test_changed_text_preparation(index, documents_path, model, processor):
    index.metadata["text_preparation"] = "old"
    with pytest.raises(EmbeddingStorageError, match="preparation"):
        SemanticRetriever(index, model, processor, JsonlDocumentStore(documents_path))


def test_vector_without_a_document_is_skipped(index, tmp_path, model, processor, caplog):
    store = JsonlDocumentStore(write_jsonl(tmp_path / "fewer.jsonl", DOCUMENTS[1:]))
    retriever = SemanticRetriever(index, model, processor, store)
    results = retriever.search("binary tree traversal", limit=2)
    assert [r.doc_id for r in results] == [105, 110]
    assert "unknown doc_id 101" in caplog.text


def test_document_without_an_embedding_is_not_returned(index, tmp_path, model, processor):
    extra = {"doc_id": 200, "title": "binary tree traversal", "body": "", "tags": []}
    store = JsonlDocumentStore(write_jsonl(tmp_path / "more.jsonl", DOCUMENTS + [extra]))
    results = SemanticRetriever(index, model, processor, store).search("binary tree")
    assert 200 not in [r.doc_id for r in results]


def test_works_with_a_store_that_returns_a_list(index, model, processor):
    class ListStore:
        def get_many(self, doc_ids):
            return [d for d in DOCUMENTS if d["doc_id"] in doc_ids]

    results = SemanticRetriever(index, model, processor, ListStore()).search("binary tree")
    assert results[0].doc_id == 101 and results[0].source == "semantic"
