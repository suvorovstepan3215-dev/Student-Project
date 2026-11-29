"""Карта расхождений: направление, сопоставимость, честные категории.

Тесты проверяют не «находит ли что-то», а не путает ли категории. Перепутать
«объяснимо дизайном» и «содержательное расхождение» хуже, чем ничего не найти:
врач получит ложный конфликт доказательств.
"""

import json
import sys
from pathlib import Path

import pytest

PROJECT = Path(__file__).resolve().parents[1]
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

import contradictions as C  # noqa: E402

CORPUS = PROJECT.parent / "evalsets" / "demo_corpus.json"


@pytest.fixture(scope="module")
def records():
    return json.loads(CORPUS.read_text(encoding="utf-8"))["records"]


# ------------------------------------------------------------------ направление
def test_negation_dominates_positive():
    """«did not reduce» — это отсутствие эффекта, а не снижение."""
    assert C.direction_of("Metformin did not significantly reduce events") == "negative"


def test_russian_negation_is_recognized():
    assert C.direction_of("Метформин не снижал частоту событий") == "negative"


def test_positive_reduction():
    assert C.direction_of("Metformin reduced the rate of events") == "positive"
    assert C.direction_of("Метформин снижает частоту событий") == "positive"


def test_increased_risk_is_its_own_direction():
    assert C.direction_of("was associated with an increased risk of atrial fibrillation") == "increased_risk"


@pytest.mark.parametrize(
    "text",
    [
        "trial evidence is limited and inconsistent",
        "the effect remains uncertain",
        "доказательства ограничены",
        "may depend on dose",
    ],
)
def test_text_admitting_uncertainty_is_not_a_claim(text):
    """Комментарий, признающий неопределённость, не утверждает направление."""
    assert C.direction_of(text) == "unknown"


# ------------------------------------------------------------------ темы
def test_topic_requires_both_anchor_and_outcome():
    assert C.topic_of("metformin and cardiovascular outcomes")
    assert not C.topic_of("metformin is taken orally twice a day")


def test_topic_is_bilingual():
    assert C.topic_of("метформин сердечно-сосудистые события")


# ------------------------------------------------------------------ утверждения
def test_retired_guideline_produces_no_claims(records):
    retired = [record for record in records if record["status"] == "retired"]
    assert retired
    assert C.detect_claims(retired) == []


def test_one_claim_per_document_and_topic(records):
    claims = C.detect_claims(records)
    keys = [(claim.doc_id, claim.topic_id) for claim in claims]
    assert len(keys) == len(set(keys))


def test_claim_keeps_citation_target(records):
    for claim in C.detect_claims(records):
        assert claim.doc_id
        assert claim.chunk_id.startswith(claim.doc_id)
        assert claim.quote


# ------------------------------------------------------------------ сопоставимость
def test_guideline_vs_trial_is_normative_not_explained(records):
    found = [item for item in C.find_contradictions(records) if item.resolution == "normative_vs_data"]
    assert found, "КР против исследования должна попадать в отдельную категорию"
    sources = {found[0].side_a.source, found[0].side_b.source}
    assert "minzdrav" in sources


def test_observational_vs_randomized_is_not_a_contradiction(records):
    for item in C.find_contradictions(records):
        designs = set(item.side_a.design) | set(item.side_b.design)
        if "observational" in designs and "randomized" in designs:
            assert item.resolution == "explained"
            assert item.comparable is False


def test_recurrence_vs_incidence_is_different_outcome(records):
    found = [item for item in C.find_contradictions(records) if item.resolution == "different_outcome"]
    assert found
    assert found[0].comparable is False


def test_substantive_conflict_exists_and_ranks_high(records):
    found = C.find_contradictions(records)
    substantive = [item for item in found if item.resolution == "substantive"]
    assert substantive, "в наборе есть два РКИ с противоположным выводом"
    # Содержательное расхождение не должно стоять в конце списка.
    assert found[0].resolution in {"normative_vs_data", "substantive"}


def test_explained_pairs_are_lower_priority_than_unexplained(records):
    found = C.find_contradictions(records)
    explained = [item.score for item in found if item.resolution == "explained"]
    unexplained = [item.score for item in found if item.resolution in {"substantive", "normative_vs_data"}]
    assert not explained or not unexplained or max(explained) < max(unexplained)


# ------------------------------------------------------------------ сводка
def test_summary_headline_matches_counts(records):
    summary = C.summarize(C.find_contradictions(records))
    assert summary["total"] == sum(
        summary[key] for key in ("substantive", "normative_vs_data", "unexplained", "explained", "different_outcome")
    )
    assert summary["needs_decision"] == summary["substantive"] + summary["normative_vs_data"] + summary["unexplained"]


def test_empty_summary_does_not_claim_agreement():
    summary = C.summarize([])
    assert summary["total"] == 0
    assert "не означает" in summary["headline"]


def test_summary_does_not_say_all_explained_when_some_are_not(records):
    summary = C.summarize(C.find_contradictions(records))
    if summary["needs_decision"]:
        assert "все объяснимы" not in summary["headline"]


# ------------------------------------------------------------------ граф
def test_graph_has_no_dangling_links(records):
    graph = C.build_contradiction_graph(records)
    ids = {node["id"] for node in graph["nodes"]}
    assert graph["links"]
    for link in graph["links"]:
        assert link["source"] in ids and link["target"] in ids


def test_graph_marks_real_conflicts_as_contradicts(records):
    graph = C.build_contradiction_graph(records)
    kinds = {link["type"] for link in graph["links"]}
    assert kinds <= {"topic_claim", "contradicts", "agrees"}
    assert "contradicts" in kinds


def test_graph_every_link_has_basis(records):
    for link in C.build_contradiction_graph(records)["links"]:
        assert link["relation_basis"]


def test_question_filter_keeps_only_relevant_topics(records):
    relevant = C.contradictions_for_question("витамин d и падения у пожилых", records)
    assert relevant
    assert all(item.topic_id == "vitamin-d-falls" for item in relevant)


def test_question_without_topic_returns_nothing(records):
    assert C.contradictions_for_question("стоимость препарата в аптеке", records) == []


# ------------------------------------------------------------------ регрессии атак
def test_guideline_against_meta_analysis_is_normative_even_with_active_comparator():
    """Атака a24: «разные компараторы» не должны прятать норматив против данных."""
    guideline = {
        "identifier": "kr:attack", "source": "minzdrav", "kind": "guideline", "status": "active",
        "title": "Клиническая рекомендация: метформин", "published": "2024",
        "abstract": "Метформин снижает частоту сердечно-сосудистых событий при сахарном диабете 2 типа.",
    }
    meta = {
        "identifier": "pmid:attack", "source": "pubmed", "kind": "meta_analysis", "status": "active",
        "title": "Metformin meta-analysis", "published": "2024",
        "abstract": "Metformin did not significantly reduce major cardiovascular events compared with active comparators.",
    }
    found = C.find_contradictions([guideline, meta])
    assert found
    assert found[0].resolution == "normative_vs_data"
