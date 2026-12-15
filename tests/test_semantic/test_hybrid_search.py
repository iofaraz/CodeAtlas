import pytest

from search_engine.search.models import SearchResult
from search_engine.semantic.models import SemanticSearchResult
from search_engine.semantic.hybrid_search import (
    HybridSearchService,
    SemanticUnavailableError,
    reciprocal_rank_fusion,
)


def results(source, *doc_ids):
    items = []
    for i, d in enumerate(doc_ids):
        fields = (d, 100.0 - i, f"t{d}", "b", [])
        # Phase 5 results have no source field.
        items.append(SearchResult(*fields) if source == "keyword"
                     else SemanticSearchResult(*fields, source))
    return items


class Fixed:
    def __init__(self, source, *doc_ids):
        self.items, self.limits = results(source, *doc_ids), []

    def search(self, query, limit=10):
        self.limits.append(limit)
        return self.items[:limit]


def test_fusion_scores_order_and_deduplication():
    fused = reciprocal_rank_fusion(
        [results("keyword", 1, 2), results("semantic", 2, 3)], k=60
    )
    assert [r.doc_id for r in fused] == [2, 1, 3]
    assert fused[0].score == pytest.approx(1 / 62 + 1 / 61)
    assert {r.source for r in fused} == {"hybrid"}


def test_repeats_in_one_list_do_not_use_a_rank():
    fused = reciprocal_rank_fusion([results("keyword", 1, 1, 2)], k=0)
    assert [(r.doc_id, r.score) for r in fused] == [(1, 1.0), (2, 0.5)]


def test_ties_break_by_doc_id():
    fused = reciprocal_rank_fusion([results("keyword", 9), results("semantic", 4)])
    assert [r.doc_id for r in fused] == [4, 9]


def test_inputs_are_not_modified_and_empty_is_fine():
    keyword = results("keyword", 1)
    reciprocal_rank_fusion([keyword, []])
    assert not hasattr(keyword[0], "source") and keyword[0].score == 100.0
    assert reciprocal_rank_fusion([[], []]) == []


def test_modes_and_candidate_depth():
    keyword, semantic = Fixed("keyword", 1, 2), Fixed("semantic", 3, 2)
    service = HybridSearchService(keyword, semantic, candidate_depth=50)
    assert [r.doc_id for r in service.search("q")] == [1, 2]
    assert [r.doc_id for r in service.search("q", mode="semantic")] == [3, 2]
    assert [r.doc_id for r in service.search("q", limit=1, mode="hybrid")] == [2]
    assert keyword.limits[-1] == semantic.limits[-1] == 50


def test_semantic_and_hybrid_modes_return_the_requested_page():
    keyword = Fixed("keyword", 1, 2, 3, 4)
    semantic = Fixed("semantic", 5, 6, 7, 8)
    service = HybridSearchService(keyword, semantic, candidate_depth=4)

    semantic_outcome = service.search_with_metadata("q", limit=2, mode="semantic", offset=2)
    hybrid_outcome = service.search_with_metadata("q", limit=2, mode="hybrid", offset=2)

    assert [result.doc_id for result in semantic_outcome.results] == [7, 8]
    assert semantic_outcome.total == 4
    assert len(hybrid_outcome.results) == 2
    assert [result.doc_id for result in hybrid_outcome.results] == [2, 6]
    assert hybrid_outcome.total == 4


def test_semantic_empty_token_query_reports_zero_total_with_offset():
    class EmptyTokenProcessor:
        @staticmethod
        def process(_query: str):
            return type("Processed", (), {"tokens": ()})()

    class EmptyKeyword(Fixed):
        query_processor = EmptyTokenProcessor()

    service = HybridSearchService(EmptyKeyword("keyword"), Fixed("semantic"))
    outcome = service.search_with_metadata("the", limit=10, mode="semantic", offset=10)

    assert outcome.results == []
    assert outcome.total == 0


def test_keyword_works_without_semantic():
    service = HybridSearchService(Fixed("keyword", 1))
    assert service.search("q")[0].doc_id == 1
    for mode in ("semantic", "hybrid"):
        with pytest.raises(SemanticUnavailableError):
            service.search("q", mode=mode)


@pytest.mark.parametrize("kwargs", [{"mode": "fuzzy"}, {"limit": 0}])
def test_invalid_request(kwargs):
    with pytest.raises(ValueError):
        HybridSearchService(Fixed("keyword", 1)).search("q", **kwargs)


@pytest.mark.parametrize("kwargs", [{"rrf_k": -1}, {"candidate_depth": 0}])
def test_invalid_configuration(kwargs):
    with pytest.raises(ValueError):
        HybridSearchService(Fixed("keyword"), **kwargs)
