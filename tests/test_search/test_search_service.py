"""Tests for Phase 5 keyword-search orchestration."""

from unittest.mock import Mock

import pytest

from backend.search_engine.query import ProcessedQuery, QueryTerm
from backend.search_engine.search import (
    CandidateDocument,
    RankedDocument,
    SearchPageResult,
    SearchResult,
    SearchService,
)


def make_dependencies():
    return {
        "query_processor": Mock(),
        "lexicon_lookup": Mock(),
        "candidate_retriever": Mock(),
        "ranker": Mock(),
        "result_hydrator": Mock(),
        "lexicon": object(),
        "barrel_storage": object(),
        "barrel_metadata": object(),
        "document_store": object(),
    }


def make_service(dependencies=None, total_documents=20):
    dependencies = dependencies or make_dependencies()
    service = SearchService(
        **dependencies,
        total_documents=total_documents,
    )
    return service, dependencies


def configure_successful_workflow(dependencies, events=None):
    events = events if events is not None else []
    processed_query = ProcessedQuery(
        raw_query="alpha beta",
        tokens=["alpha", "beta"],
        unique_tokens=["alpha", "beta"],
    )
    query_terms = [QueryTerm("alpha", 1, 2), QueryTerm("beta", 2, 3)]
    candidates = [CandidateDocument(8, []), CandidateDocument(3, [])]
    ranked_documents = [RankedDocument(8, 4.5), RankedDocument(3, 2.0)]
    results = [
        SearchResult(8, 4.5, "Title 8", "Body 8", ["alpha"]),
        SearchResult(3, 2.0, "Title 3", "Body 3", ["beta"]),
    ]

    dependencies["query_processor"].process.side_effect = lambda query: (
        events.append("process") or processed_query
    )
    dependencies["lexicon_lookup"].resolve.side_effect = (
        lambda processed, lexicon: events.append("resolve") or query_terms
    )
    dependencies["candidate_retriever"].retrieve.side_effect = (
        lambda terms, storage, metadata: events.append("retrieve") or candidates
    )
    dependencies["ranker"].rank.side_effect = (
        lambda found, terms, total, limit: events.append("rank")
        or ranked_documents
    )
    dependencies["result_hydrator"].hydrate.side_effect = (
        lambda ranked, store: events.append("hydrate") or results
    )

    return processed_query, query_terms, candidates, ranked_documents, results


def test_complete_workflow_preserves_order_and_dependencies():
    dependencies = make_dependencies()
    events = []
    processed, terms, candidates, ranked, expected_results = (
        configure_successful_workflow(dependencies, events)
    )
    service, _ = make_service(dependencies, total_documents=12)

    results = service.search("alpha beta", limit=4)

    assert results == expected_results
    assert events == ["process", "resolve", "retrieve", "rank", "hydrate"]
    dependencies["query_processor"].process.assert_called_once_with("alpha beta")
    dependencies["lexicon_lookup"].resolve.assert_called_once_with(
        processed, dependencies["lexicon"]
    )
    dependencies["candidate_retriever"].retrieve.assert_called_once_with(
        terms,
        dependencies["barrel_storage"],
        dependencies["barrel_metadata"],
    )
    dependencies["ranker"].rank.assert_called_once_with(
        candidates,
        terms,
        12,
        4,
    )
    dependencies["result_hydrator"].hydrate.assert_called_once_with(
        ranked,
        dependencies["document_store"],
    )


@pytest.mark.parametrize("query", ["", " \t\n "])
def test_empty_or_whitespace_query_skips_downstream_components(query):
    dependencies = make_dependencies()
    dependencies["query_processor"].process.return_value = ProcessedQuery(
        query, [], []
    )
    service, _ = make_service(dependencies)

    assert service.search(query) == []

    dependencies["query_processor"].process.assert_called_once_with(query)
    dependencies["lexicon_lookup"].resolve.assert_not_called()
    dependencies["candidate_retriever"].retrieve.assert_not_called()
    dependencies["ranker"].rank.assert_not_called()
    dependencies["result_hydrator"].hydrate.assert_not_called()


def test_unknown_query_terms_skip_retrieval_and_later_stages():
    dependencies = make_dependencies()
    processed_query = ProcessedQuery("unknown", ["unknown"], ["unknown"])
    dependencies["query_processor"].process.return_value = processed_query
    dependencies["lexicon_lookup"].resolve.return_value = []
    service, _ = make_service(dependencies)

    assert service.search("unknown") == []

    dependencies["lexicon_lookup"].resolve.assert_called_once_with(
        processed_query, dependencies["lexicon"]
    )
    dependencies["candidate_retriever"].retrieve.assert_not_called()
    dependencies["ranker"].rank.assert_not_called()
    dependencies["result_hydrator"].hydrate.assert_not_called()


def test_partial_unknown_query_term_skips_retrieval_for_all_terms_match():
    dependencies = make_dependencies()
    dependencies["query_processor"].process.return_value = ProcessedQuery(
        "alpha unknown", ["alpha", "unknown"], ["alpha", "unknown"]
    )
    dependencies["lexicon_lookup"].resolve.return_value = [QueryTerm("alpha", 1, 2)]
    service, _ = make_service(dependencies)

    assert service.search("alpha unknown") == []
    dependencies["candidate_retriever"].retrieve.assert_not_called()
    dependencies["ranker"].rank.assert_not_called()
    dependencies["result_hydrator"].hydrate.assert_not_called()


def test_multiword_and_single_word_keyword_search_with_normalization(tmp_path):
    from backend.search_engine.indexing.barrels import (
        BarrelGenerator,
        BarrelMetadata,
        BarrelStorage,
    )
    from backend.search_engine.indexing.forward_index import ForwardIndex
    from backend.search_engine.indexing.inverted_index import InvertedIndex
    from backend.search_engine.indexing.lexicon import Lexicon
    from backend.search_engine.preprocessing.pipeline import (
        document_to_dict,
        process_row,
    )
    from backend.search_engine.query import LexiconLookup, QueryProcessor
    from backend.search_engine.search import (
        CandidateRetriever,
        DocumentStore,
        Ranker,
        ResultHydrator,
    )

    raw_docs = [
        {
            "doc_id": 1,
            "title": "Graph shortest path",
            "body": "Dijkstra algorithm on weighted graph",
            "tags": ["graphs"],
        },
        {
            "doc_id": 2,
            "title": "Graph shortest path with priority queue",
            "body": "Dijkstra algorithm using binary heap and weighted graph",
            "tags": ["graphs", "algorithms"],
        },
        {
            "doc_id": 3,
            "title": "Dijkstra algorithm in weighted graph",
            "body": "Shortest path in graph with priority queue and heap",
            "tags": ["graphs"],
        },
    ]
    processed = [
        document_to_dict(
            process_row(
                {
                    "Id": str(doc["doc_id"]),
                    "PostTypeId": "1",
                    "Title": doc["title"],
                    "Body": doc["body"],
                    "Tags": "".join(f"<{tag}>" for tag in doc["tags"]),
                }
            )
        )
        for doc in raw_docs
    ]
    docs_path = tmp_path / "documents.jsonl"
    docs_path.write_text(
        "\n".join(__import__("json").dumps(d) for d in processed) + "\n",
        encoding="utf-8",
    )
    lexicon = Lexicon.build(processed)
    forward = ForwardIndex.build(processed, lexicon)
    inverted = InvertedIndex()
    inverted.build_from_forward_records(
        {"doc_id": doc_id, "terms": [entry.to_dict() for entry in entries]}
        for doc_id, entries in forward.iter_documents()
    )
    inverted_path = inverted.save(tmp_path / "inverted")
    barrels_dir = tmp_path / "barrels"
    BarrelGenerator(inverted_path, barrels_dir, barrel_capacity=100).generate()

    service = SearchService(
        query_processor=QueryProcessor(),
        lexicon_lookup=LexiconLookup(),
        candidate_retriever=CandidateRetriever(),
        ranker=Ranker(),
        result_hydrator=ResultHydrator(),
        lexicon=lexicon,
        barrel_storage=BarrelStorage(barrels_dir),
        barrel_metadata=BarrelMetadata.load(barrels_dir / "barrel_metadata.json"),
        document_store=DocumentStore(docs_path),
        total_documents=len(processed),
    )

    # 4-term query: doc 1 has only 3 of the 4 terms (missing "heap"), docs 2 and 3 have all 4.
    four_term_results = service.search("GRAPH shortest PATH heap", limit=10)
    assert {r.doc_id for r in four_term_results} == {2, 3}
    assert four_term_results[0].score >= four_term_results[1].score

    # Missing term excludes everything.
    assert service.search("graph shortest path nonexistentterm", limit=10) == []

    # Single-word search still returns all matching docs.
    single_term_results = service.search("graph", limit=10)
    assert {r.doc_id for r in single_term_results} == {1, 2, 3}


def test_no_candidates_skips_ranking_and_hydration():
    dependencies = make_dependencies()
    dependencies["query_processor"].process.return_value = ProcessedQuery(
        "alpha", ["alpha"], ["alpha"]
    )
    dependencies["lexicon_lookup"].resolve.return_value = [QueryTerm("alpha", 1, 2)]
    dependencies["candidate_retriever"].retrieve.return_value = []
    service, _ = make_service(dependencies)

    assert service.search("alpha") == []

    dependencies["ranker"].rank.assert_not_called()
    dependencies["result_hydrator"].hydrate.assert_not_called()


def test_empty_ranked_results_skip_hydration():
    dependencies = make_dependencies()
    configure_successful_workflow(dependencies)
    dependencies["ranker"].rank.side_effect = None
    dependencies["ranker"].rank.return_value = []
    service, _ = make_service(dependencies)

    assert service.search("alpha beta") == []
    dependencies["result_hydrator"].hydrate.assert_not_called()


def test_ranker_receives_requested_limit():
    dependencies = make_dependencies()
    processed, terms, candidates, _, _ = configure_successful_workflow(dependencies)
    service, _ = make_service(dependencies, total_documents=6)

    service.search("alpha beta", limit=2)

    dependencies["ranker"].rank.assert_called_once_with(
        candidates,
        terms,
        6,
        2,
    )


def test_search_page_offsets_results_and_reports_total_matches():
    dependencies = make_dependencies()
    _processed, terms, candidates, ranked, results = configure_successful_workflow(dependencies)
    dependencies["ranker"].rank.side_effect = None
    dependencies["ranker"].rank.return_value = ranked
    dependencies["result_hydrator"].hydrate.side_effect = None
    dependencies["result_hydrator"].hydrate.return_value = [results[1]]
    service, _ = make_service(dependencies)

    page = service.search_page("alpha beta", limit=1, offset=1)

    assert page == SearchPageResult([results[1]], total=len(candidates))
    dependencies["ranker"].rank.assert_called_once_with(candidates, terms, 20, 2)
    dependencies["result_hydrator"].hydrate.assert_called_once_with(
        [ranked[1]], dependencies["document_store"]
    )


def test_ranker_receives_metadata_for_all_keyword_candidates():
    dependencies = make_dependencies()
    processed, terms, candidates, ranked, results = configure_successful_workflow(dependencies)
    metadata = {candidate.doc_id: {"score": 4, "view_count": 9} for candidate in candidates}
    document_store = Mock()
    document_store.get_metadata_many.return_value = metadata
    dependencies["document_store"] = document_store
    dependencies["ranker"].rank.side_effect = None
    dependencies["ranker"].rank.return_value = ranked
    service, _ = make_service(dependencies, total_documents=6)

    assert service.search("alpha beta", limit=2) == results
    document_store.get_metadata_many.assert_called_once_with(
        [candidate.doc_id for candidate in candidates]
    )
    dependencies["ranker"].rank.assert_called_once_with(
        candidates,
        terms,
        6,
        2,
        metadata_by_doc_id=metadata,
    )


@pytest.mark.parametrize("query", [None, 42, ["alpha"]])
def test_rejects_non_string_queries(query):
    service, dependencies = make_service()

    with pytest.raises(TypeError, match="query must be a string"):
        service.search(query)

    dependencies["query_processor"].process.assert_not_called()


@pytest.mark.parametrize(
    "limit, error_type",
    [
        pytest.param(True, TypeError, id="bool"),
        pytest.param(1.5, TypeError, id="non-integer"),
        pytest.param(0, ValueError, id="zero"),
        pytest.param(-1, ValueError, id="negative"),
    ],
)
def test_rejects_invalid_limits(limit, error_type):
    service, dependencies = make_service()

    with pytest.raises(error_type, match="limit"):
        service.search("alpha", limit=limit)

    dependencies["query_processor"].process.assert_not_called()


@pytest.mark.parametrize(
    "total_documents, error_type",
    [
        pytest.param(True, TypeError, id="bool"),
        pytest.param(1.5, TypeError, id="non-integer"),
        pytest.param(0, ValueError, id="zero"),
        pytest.param(-1, ValueError, id="negative"),
    ],
)
def test_rejects_invalid_total_document_counts(total_documents, error_type):
    with pytest.raises(error_type, match="total_documents"):
        make_service(total_documents=total_documents)


@pytest.mark.parametrize(
    "failing_dependency, method",
    [
        ("query_processor", "process"),
        ("lexicon_lookup", "resolve"),
        ("candidate_retriever", "retrieve"),
        ("ranker", "rank"),
        ("result_hydrator", "hydrate"),
    ],
)
def test_propagates_dependency_exceptions(failing_dependency, method):
    dependencies = make_dependencies()
    configure_successful_workflow(dependencies)
    error = RuntimeError(f"{failing_dependency} failed")
    getattr(dependencies[failing_dependency], method).side_effect = error
    service, _ = make_service(dependencies)

    with pytest.raises(RuntimeError) as exc_info:
        service.search("alpha beta")

    assert exc_info.value is error
