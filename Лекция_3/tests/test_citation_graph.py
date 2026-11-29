"""Граф цитирований: идентификаторы, рёбра, общий фундамент.

Главная опасность такого графа — молча оказаться пустым из-за несовпадения
написаний идентификаторов. Тогда «связей нет» читается как «не цитируют».
"""

import json
import sys
from pathlib import Path

import pytest

PROJECT = Path(__file__).resolve().parents[1]
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

import citation_graph as CG  # noqa: E402

CORPUS = PROJECT.parent / "evalsets" / "demo_corpus.json"


@pytest.fixture(scope="module")
def records():
    return json.loads(CORPUS.read_text(encoding="utf-8"))["records"]


@pytest.fixture(scope="module")
def graph(records):
    return CG.build_citation_graph(records)


# ------------------------------------------------------------------ нормализация
@pytest.mark.parametrize(
    "raw,expected",
    [
        ("https://doi.org/10.1056/ABC", "doi:10.1056/abc"),
        ("doi:10.1056/ABC", "doi:10.1056/abc"),
        ("10.1056/ABC", "doi:10.1056/abc"),
        ("https://openalex.org/W123456", "w123456"),
        ("W123456", "w123456"),
        ("pmid:91001", "pmid:91001"),
        ("91001", "pmid:91001"),
        ("https://pubmed.ncbi.nlm.nih.gov/91001", "pmid:91001"),
    ],
)
def test_identifier_normalization(raw, expected):
    assert CG.normalize_id(raw) == expected


def test_empty_identifier_stays_empty():
    assert CG.normalize_id("") == ""
    assert CG.normalize_id(None) == ""


def test_record_ids_merge_pubmed_and_pmid_spellings():
    ids = CG._record_ids({"identifier": "pubmed:91001"})
    assert "pmid:91001" in ids


# ------------------------------------------------------------------ рёбра
def test_graph_has_edges_and_no_dangling_links(graph):
    ids = {node["id"] for node in graph["nodes"]}
    assert graph["links"], "в наборе есть записи со ссылками"
    for link in graph["links"]:
        assert link["source"] in ids
        assert link["target"] in ids


def test_every_link_has_relation_basis(graph):
    for link in graph["links"]:
        assert link["relation_basis"]
        assert link["type"] == "cites"


def test_edge_appears_for_known_reference(records, graph):
    """pmid:91002 ссылается на pmid:91001 — ребро обязано существовать."""
    pairs = {(link["source"], link["target"]) for link in graph["links"]}
    assert ("pmid:91002", "pmid:91001") in pairs


def test_self_reference_is_ignored(records):
    crafted = [
        {"identifier": "pmid:1", "title": "A", "abstract": "x", "referenced_works": ["pmid:1"]},
    ]
    g = CG.build_citation_graph(crafted)
    assert all(link["source"] != link["target"] for link in g["links"])


def test_missing_references_do_not_break_graph():
    g = CG.build_citation_graph([{"identifier": "pmid:1", "title": "A", "abstract": "x"}])
    assert g["nodes"]
    assert g["links"] == []
    assert g["meta"]["with_references"] == 0


# ------------------------------------------------------------------ уровни и годы
def test_meta_analysis_is_above_primary_study(graph):
    by_type = {node["type"]: node["level"] for node in graph["nodes"]}
    assert by_type["meta"] > by_type["rct"]
    assert by_type["review"] > by_type["rct"]


def test_year_is_extracted_or_absent(records, graph):
    for node in graph["nodes"]:
        if node.get("year") is not None:
            assert CG.MIN_YEAR <= node["year"] <= CG.MAX_YEAR
    years = [node["year"] for node in graph["nodes"] if node.get("year")]
    assert years, "в наборе указаны годы"


def test_guideline_is_recognized_by_source(records, graph):
    guidelines = [node for node in graph["nodes"] if node["type"] == "guideline"]
    assert guidelines


# ------------------------------------------------------------------ хабы и фундамент
def test_hub_summary_prefers_incoming_links(graph):
    hubs = CG.hub_summary(graph)
    assert hubs
    incoming = [hub["incoming"] for hub in hubs]
    assert incoming == sorted(incoming, reverse=True)
    assert all(value > 0 for value in incoming)


def test_ancestors_follow_reference_direction(graph):
    ancestors = CG.ancestors(graph, "pmid:91002")
    assert "pmid:91001" in ancestors
    # Работа не может быть своим собственным предком.
    assert "pmid:91002" not in ancestors


def test_shared_foundation_finds_common_reference(graph):
    """Две работы по витамину D обе ссылаются на pmid:91004."""
    shared = CG.shared_foundation(graph, "pmid:91005", "pmid:91014")
    assert "pmid:91004" in shared


def test_shared_foundation_is_empty_for_unrelated_works(graph):
    assert CG.shared_foundation(graph, "pmid:91002", "pmid:91012") == []


# ------------------------------------------------------------------ честность метаданных
def test_meta_says_absence_of_edge_is_not_absence_of_citation(graph):
    note = graph["meta"]["note"]
    assert "не означает" in note


def test_meta_reports_external_and_included_counts(graph):
    assert graph["meta"]["node_count"] == len(graph["nodes"])
    assert graph["meta"]["link_count"] == len(graph["links"])
    assert graph["meta"]["max_incoming"] >= 1


def test_graph_marks_direction_like_contradictions(graph):
    directions = {node.get("direction") for node in graph["nodes"] if node["type"] != "guideline"}
    assert directions & {"positive", "negative", "increased_risk", "unknown"}
