"""AutocompleteService: normalization, limits, lexicon loading, persistence."""

import json

import pytest

from search_engine.autocomplete.autocomplete_service import (
    AutocompleteService,
    DefaultPrefixNormalizer,
)
from search_engine.autocomplete.lexicon_reader import LexiconFormatError, iter_lexicon_terms
from search_engine.autocomplete.trie import Trie
from search_engine.autocomplete.trie_storage import (
    FORMAT_NAME,
    TrieFormatError,
    load_trie,
    save_trie,
)
from search_engine.query.query_processor import QueryProcessor

LEXICON = [
    {"term_id": 1, "term": "binary", "df": 10},
    {"term_id": 2, "term": "binary-search", "df": 8},
    {"term_id": 3, "term": "binary-tree", "df": 12},
    {"term_id": 4, "term": "tree", "df": 7},
]


def write_lexicon(path, rows):
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    return path


@pytest.fixture
def service(tmp_path):
    lex = write_lexicon(tmp_path / "lexicon.jsonl", LEXICON)
    return AutocompleteService.from_lexicon(lex, normalizer=DefaultPrefixNormalizer().normalize)


def test_suggest_ranked(service):
    assert service.suggest("bin") == ["binary-tree", "binary", "binary-search"]
    assert service.term_count == 4


def test_default_limit_is_five(tmp_path):
    rows = [{"term_id": i + 1, "term": "t%02d" % i, "df": i + 1} for i in range(20)]
    svc = AutocompleteService.from_lexicon(write_lexicon(tmp_path / "l.jsonl", rows),
                                           normalizer=str.lower)
    assert len(svc.suggest("t")) == 5
    assert len(svc.suggest("t", 12)) == 12
    assert svc.suggest("t", 0) == []


@pytest.mark.parametrize("prefix", ["BIN", "  Bin  ", "bIn"])
def test_mixed_case_and_whitespace_normalized(service, prefix):
    assert service.suggest(prefix, 1) == ["binary-tree"]


@pytest.mark.parametrize("prefix", ["", "   ", "zzz", "\t"])
def test_empty_unknown_and_multiword_prefix(service, prefix):
    assert service.suggest(prefix) == []


def test_multiword_prefix_completes_final_token(service):
    assert service.suggest("binary tr") == ["binary tree"]


def test_uses_injected_normalizer(tmp_path):
    lex = write_lexicon(tmp_path / "l.jsonl", LEXICON)
    svc = AutocompleteService.from_lexicon(lex, normalizer=lambda s: s.replace("_", "-").lower())
    assert svc.suggest("Binary_", 5)[0] == "binary-tree"


def test_accepts_object_with_normalize_method(tmp_path):
    class FakeProcessor:
        def normalize(self, q):
            return q.lower()

    svc = AutocompleteService.from_lexicon(write_lexicon(tmp_path / "l.jsonl", LEXICON),
                                           normalizer=FakeProcessor())
    assert svc.suggest("TREE") == ["tree"]


def test_default_normalizer_resolution_works(tmp_path):
    svc = AutocompleteService.from_lexicon(write_lexicon(tmp_path / "l.jsonl", LEXICON))
    assert svc.suggest("tree") == ["tree"]


def test_deterministic_and_no_duplicates(service):
    first = service.suggest("b", 10)
    assert service.suggest("b", 10) == first
    assert len(first) == len(set(first))


def test_invalid_arguments(service):
    with pytest.raises(TypeError):
        service.suggest(None)
    with pytest.raises(TypeError):
        service.suggest("a", "5")
    with pytest.raises(TypeError):
        service.suggest("a", True)
    with pytest.raises(ValueError):
        service.suggest("a", -1)


def test_constructor_validation():
    with pytest.raises(TypeError):
        AutocompleteService("not a trie")
    with pytest.raises(TypeError):
        AutocompleteService(Trie(), normalizer=42)


def test_lexicon_not_modified(tmp_path):
    lex = write_lexicon(tmp_path / "l.jsonl", LEXICON)
    before = lex.read_bytes()
    AutocompleteService.from_lexicon(lex).suggest("bin")
    assert lex.read_bytes() == before


def test_suggestions_are_valid_lexicon_terms(service):
    terms = {r["term"] for r in LEXICON}
    assert set(service.suggest("b", 10)) <= terms


# ---------------- Lexicon reader ---------------- #
def test_lexicon_directory_is_read_in_order(tmp_path):
    write_lexicon(tmp_path / "b.jsonl", [LEXICON[1]])
    write_lexicon(tmp_path / "a.jsonl", [LEXICON[0]])
    assert [t for t, _ in iter_lexicon_terms(tmp_path)] == ["binary", "binary-search"]


def test_reader_accepts_phase3_lexicon_output(tmp_path):
    from backend.search_engine.indexing.lexicon import Lexicon

    lexicon = Lexicon.build([
        {"title_tokens": ["Zulu", "alpha"], "body_tokens": [], "tag_tokens": []},
        {"title_tokens": ["alpha"], "body_tokens": [], "tag_tokens": []},
    ])
    lexicon.save(tmp_path)
    assert list(iter_lexicon_terms(tmp_path / "indexes" / "lexicon" / "lexicon.jsonl")) == [
        ("alpha", 2),
        ("zulu", 1),
    ]


@pytest.mark.parametrize("rows", [
    [{"term_id": 1, "term": "alpha", "df": 0}],
    [{"term_id": 1, "term": "alpha", "df": True}],
    [{"term_id": 1, "term": "alpha", "df": -1}],
    [{"term_id": 1, "term": "alpha", "df": 1.0}],
    [{"term_id": 1, "term": "alpha", "df": "1"}],
    [{"term_id": True, "term": "alpha", "df": 1}],
    [{"term_id": -1, "term": "alpha", "df": 1}],
    [{"term_id": 1.0, "term": "alpha", "df": 1}],
    [{"term_id": "1", "term": "alpha", "df": 1}],
    [
        {"term_id": 1, "term": "alpha", "df": 1},
        {"term_id": 3, "term": "beta", "df": 1},
    ],
    [
        {"term_id": 1, "term": "beta", "df": 1},
        {"term_id": 2, "term": "alpha", "df": 1},
    ],
])
def test_lexicon_rejects_records_outside_phase3_contract(tmp_path, rows):
    path = write_lexicon(tmp_path / "invalid.jsonl", rows)
    with pytest.raises(LexiconFormatError):
        list(iter_lexicon_terms(path))


def test_shared_normalization_preserves_technical_punctuation_and_prefix_policy():
    trie = Trie()
    for term in ("c++", "c#", "node.js", "binary", "binary-tree"):
        trie.insert(term, 1)
    service = AutocompleteService(trie, normalizer=QueryProcessor())

    assert service.suggest("C ++") == ["c++"]
    assert service.suggest("node.") == ["node.js"]
    assert service.suggest("binar") == ["binary", "binary-tree"]
    assert service.suggest("binary tree") == []
    assert service.suggest("   ") == []


def test_lexicon_missing(tmp_path):
    with pytest.raises(FileNotFoundError):
        iter_lexicon_terms(tmp_path / "nope.jsonl")
    with pytest.raises(FileNotFoundError):
        iter_lexicon_terms(tmp_path)  # empty directory


@pytest.mark.parametrize("line", [
    "{bad json", "[]", "", '{"term_id":1,"df":1}', '{"term":"","df":1}',
    '{"term":"a","df":-1}', '{"term":"a","df":"2"}', '{"term":"a"}',
    '{"term_id":0,"term":"a","df":1}', '{"term_id":true,"term":"a","df":1}',
])
def test_lexicon_invalid_lines(tmp_path, line):
    path = tmp_path / "l.jsonl"
    path.write_text(line + "\n", encoding="utf-8")
    with pytest.raises(LexiconFormatError):
        list(iter_lexicon_terms(path))


def test_lexicon_invalid_utf8(tmp_path):
    path = tmp_path / "l.jsonl"
    path.write_bytes(b"\xff\xfe\n")
    with pytest.raises(LexiconFormatError):
        list(iter_lexicon_terms(path))


# ---------------- Persistence ---------------- #
def test_save_load_round_trip(tmp_path, service):
    path = tmp_path / "out" / "trie.jsonl"
    trie = Trie()
    for r in LEXICON:
        trie.insert(r["term"], r["df"])
    assert save_trie(trie, path) == 4
    loaded = load_trie(path)
    assert list(loaded.iter_terms()) == list(trie.iter_terms())
    svc = AutocompleteService.from_saved_trie(path, normalizer=str.lower)
    assert svc.suggest("bin") == service.suggest("bin")
    assert [p.name for p in path.parent.iterdir()] == ["trie.jsonl"]


def test_load_missing_file(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_trie(tmp_path / "nope.jsonl")


def _write(path, lines):
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def header(count=1, **over):
    h = {"format": FORMAT_NAME, "format_version": 1, "term_count": count}
    h.update(over)
    return json.dumps(h)


@pytest.mark.parametrize("lines", [
    [],
    ["{bad"],
    [header(format="other"), '["a",1]'],
    [header(format_version=99), '["a",1]'],
    [header(term_count=-1)],
    [header(count=2), '["a",1]'],                       # count mismatch
    [header(count=2), '["b",1]', '["a",1]'],            # out of order
    [header(count=2), '["a",1]', '["a",2]'],            # duplicate
    [header(), '["a"]'],
    [header(), '["",1]'],
    [header(), '["a",-1]'],
    [header(), '{"a":1}'],
    ['[1,2]'],
])
def test_load_invalid_files(tmp_path, lines):
    path = tmp_path / "t.jsonl"
    path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    with pytest.raises(TrieFormatError):
        load_trie(path)


@pytest.mark.parametrize("version", [1.0, True, "1", 99])
def test_load_rejects_non_integer_or_unsupported_format_version(tmp_path, version):
    path = _write(tmp_path / "t.jsonl", [header(format_version=version), '["a",1]'])
    with pytest.raises(TrieFormatError):
        load_trie(path)


def test_failed_save_keeps_existing_file(tmp_path, monkeypatch):
    path = tmp_path / "trie.jsonl"
    good = Trie()
    good.insert("keep", 1)
    save_trie(good, path)
    before = path.read_bytes()

    bad = Trie()
    bad.insert("new", 1)
    import search_engine.autocomplete.trie_storage as storage
    monkeypatch.setattr(storage.os, "replace",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(storage.TrieWriteError):
        save_trie(bad, path)
    assert path.read_bytes() == before
    assert [p.name for p in tmp_path.iterdir()] == ["trie.jsonl"]


def test_save_error_when_parent_is_a_file(tmp_path):
    blocker = tmp_path / "blocked"
    blocker.write_text("x")
    from search_engine.autocomplete.trie_storage import TrieWriteError
    with pytest.raises(TrieWriteError):
        save_trie(Trie(), blocker / "trie.jsonl")
