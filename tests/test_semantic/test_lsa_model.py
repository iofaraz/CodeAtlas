import numpy as np
import pytest

from semantic_helpers import write_jsonl
from search_engine.semantic.document_embeddings import build_document_embeddings
from search_engine.semantic.document_store import JsonlDocumentStore
from search_engine.semantic.embedding_model import ModelUnavailableError
from search_engine.semantic.embedding_storage import EmbeddingStorageError, load_embeddings
from search_engine.semantic.lsa_model import LsaModel, load_query_model
from search_engine.semantic.semantic_retriever import SemanticRetriever

TEXTS = [
    "car engine repair", "car automobile engine", "automobile engine oil",
    "banana bread recipe", "bread flour recipe", "banana flour cake",
]


@pytest.fixture
def corpus(tmp_path):
    documents = [{"doc_id": i, "title": t, "body": "", "tags": []} for i, t in enumerate(TEXTS, 1)]
    return write_jsonl(tmp_path / "lsa.jsonl", documents)


def test_finds_related_documents_without_shared_words(corpus, tmp_path, processor):
    model = LsaModel.fit(corpus, dimension=2, min_df=1)
    model.save(tmp_path / "index")
    build_document_embeddings(corpus, tmp_path / "index", model)
    index = load_embeddings(tmp_path / "index")
    loaded = load_query_model(tmp_path / "index", index.metadata)
    retriever = SemanticRetriever(index, loaded, processor, JsonlDocumentStore(corpus))
    # "repair" occurs only with car terms, so all three car documents come first.
    assert {r.doc_id for r in retriever.search("repair", limit=3)} == {1, 2, 3}


def test_save_and_load_give_the_same_model(corpus, tmp_path):
    model = LsaModel.fit(corpus, dimension=3)
    model.save(tmp_path)
    loaded = LsaModel.load(tmp_path)
    assert (loaded.version, loaded.dimension) == (model.version, 3)
    assert np.array_equal(loaded.embed_query("car engine"), model.embed_query("car engine"))


def test_unknown_words_give_a_zero_vector(corpus):
    assert not LsaModel.fit(corpus, dimension=2).embed_query("zzz").any()


def test_refit_with_other_settings_is_rejected(corpus, tmp_path, processor):
    build_document_embeddings(corpus, tmp_path, LsaModel.fit(corpus, dimension=3))
    other = LsaModel.fit(corpus, dimension=2)
    with pytest.raises(EmbeddingStorageError):
        SemanticRetriever(load_embeddings(tmp_path), other, processor, JsonlDocumentStore(corpus))


def test_dimension_is_capped_by_corpus_size(corpus):
    assert LsaModel.fit(corpus, dimension=500).dimension == 5


def test_invalid_input(corpus, tmp_path):
    with pytest.raises(ValueError):
        LsaModel.fit(corpus, dimension=0)
    with pytest.raises(ValueError):
        LsaModel.fit(write_jsonl(tmp_path / "empty.jsonl", []))
    with pytest.raises(ModelUnavailableError):
        LsaModel.load(tmp_path)


def test_load_query_model_rejects_non_lsa_metadata(tmp_path):
    from search_engine.semantic.lsa_model import load_query_model

    with pytest.raises(ModelUnavailableError):
        load_query_model(tmp_path, {"model_name": "BAAI/bge-small-en-v1.5"})
