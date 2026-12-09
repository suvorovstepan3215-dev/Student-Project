"""Честный отказ: лучше пустой экран, чем уверенная выдача по чужому вопросу.

Поиск всегда возвращает top-k. Если ответа в источниках нет, он вернёт «лучшее
из плохого», и это самый опасный режим для врача. Здесь проверяется, что отказ
срабатывает по правилу, а не по настроению модели.
"""

import json
import sys
from datetime import date
from pathlib import Path

import pytest

PROJECT = Path(__file__).resolve().parents[1]
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

import drug_entity  # noqa: E402
import evidence_rag as R  # noqa: E402
import mcp_service  # noqa: E402
from evidence_index import build_index  # noqa: E402

DATA = json.loads((PROJECT.parent / "evalsets" / "retrieval_eval.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def index():
    return build_index(DATA["corpus"])


# ------------------------------------------------------------------ покрытие
def test_coverage_is_low_for_unrelated_question(index):
    assert index.coverage("стоимость эмпаглифлозина в аптеках москвы") < R.REFUSAL_THRESHOLD


def test_coverage_is_high_for_answerable_question(index):
    assert index.coverage("metformin first line type 2 diabetes") >= 0.5


def test_coverage_of_empty_query_is_zero(index):
    assert index.coverage("") == 0.0


# ------------------------------------------------------------------ порог
def test_threshold_is_documented_in_release():
    import yaml

    release = yaml.safe_load((PROJECT.parent / "governance" / "release.yaml").read_text(encoding="utf-8"))
    assert release["thresholds"]["refusal_support_min"] == pytest.approx(R.REFUSAL_THRESHOLD)


def test_support_score_rewards_relevant_fragments():
    relevant = [{"title": "Metformin renal", "text": "Metformin and renal function assessment."}]
    assert R.support_score(relevant, ["metformin renal function"]) >= 0.5


def test_support_score_is_zero_without_fragments():
    assert R.support_score([], ["metformin"]) == 0.0


# ------------------------------------------------------------------ поведение RAG
@pytest.fixture
def weak_source(monkeypatch):
    class Brief:
        items = [
            {
                "identifier": "pmid:1",
                "source": "pubmed",
                "title": "Vitamin D and falls",
                "abstract": "Vitamin D supplementation reduced falls in older adults.",
                "published": "2023",
                "url": "https://example.org/1",
            }
        ]
        errors = []
        warnings = []
        source_statuses = {}

    monkeypatch.setattr(R, "search_evidence", lambda **kwargs: Brief())
    monkeypatch.setattr(
        mcp_service,
        "search_guideline_mentions",
        lambda **kwargs: {"items": [], "errors": [], "warnings": [], "source_statuses": {}},
    )


def test_unrelated_question_is_refused_without_calling_model(weak_source, monkeypatch):
    called = {"count": 0}

    def fake_llm(*args, **kwargs):
        called["count"] += 1
        return {"text": "ответ [1]", "model": "stub", "provider": "local", "in_perimeter": True, "usage": {}}

    monkeypatch.setattr(R, "chat_completion", fake_llm)
    result = R.answer_with_rag("стоимость метформина в аптеках", date_from=date(2020, 1, 1), date_to=date(2025, 1, 1))
    assert result["refused"] is True
    assert result["llm_used"] is False
    assert called["count"] == 0, "на отказе модель не должна вызываться вовсе"
    assert "нет ответа" in result["answer"]


def test_refusal_is_explicit_in_result(weak_source):
    result = R.answer_with_rag("стоимость метформина в аптеках", date_from=date(2020, 1, 1), date_to=date(2025, 1, 1), use_llm=False)
    assert result["is_refusal"] is True
    assert result["refusal_reason"]


def test_refusal_answer_is_not_penalized_by_claim_check(weak_source):
    result = R.answer_with_rag("стоимость метформина в аптеках", date_from=date(2020, 1, 1), date_to=date(2025, 1, 1), use_llm=False)
    assert result["claim_check"]["problem_sentences"] == []
    assert result["answer_trusted"] is True


# ------------------------------------------------------------------ словарь классов
@pytest.mark.parametrize(
    "text,expected",
    [
        ("агонисты рецепторов ГПП-1", "glp1"),
        ("витамин D и падения", "vitamin_d"),
        ("омега-3 жирные кислоты", "omega3"),
        ("ограничение натрия", "sodium"),
        ("ингибиторы SGLT2", "sglt2"),
        ("статины", "statin"),
    ],
)
def test_class_dictionary_resolves_russian_terms(text, expected):
    ids = [entry["id"] for entry in drug_entity.resolve_term_class(text)]
    assert expected in ids


def test_class_dictionary_has_english_forms():
    terms = drug_entity.expand_class_terms("агонистами рецепторов ГПП-1")
    assert any("glp-1 receptor agonist" in term.lower() for term in terms)


def test_class_dictionary_does_not_match_inside_words():
    assert drug_entity.resolve_term_class("сольватация") == [] or all(
        entry["id"] != "sodium" for entry in drug_entity.resolve_term_class("сольватация")
    )


def test_query_terms_include_class_expansion():
    terms = R.build_query_terms("причины прекращения терапии агонистами рецепторов ГПП-1", [])
    joined = " ".join(terms).lower()
    assert "glp-1" in joined


# ------------------------------------------------------------------ метрика оценки
def test_eval_reports_refusal_separately_from_recall():
    import eval_retrieval

    report = eval_retrieval.evaluate(k=4)
    assert report["refusal"]["unanswerable"] >= 1
    assert "recall" in report["arms"]["hybrid"]
    # Отказ не должен попадать в число промахов поиска.
    assert len(report["arms"]["hybrid"]["misses"]) <= report["answerable_questions"]


def test_eval_curve_is_monotonic_in_refusals():
    import eval_retrieval

    report = eval_retrieval.evaluate(k=4)
    curve = report["refusal"]["curve"]
    rates = [point["refusal_rate_when_no_answer"] for point in curve]
    assert rates == sorted(rates), "с ростом порога отказов не может становиться меньше"


# ---------------------------------------------------------------- вне назначения
def test_price_question_is_refused_as_out_of_scope():
    """Цена — не «низкая опора»: по названию препарата совпадение может быть высоким."""
    result = R.answer_with_rag("стоимость эмпаглифлозина в аптеках москвы", date_from=date(2020, 1, 1), date_to=date(2025, 1, 1), use_llm=False, offline=True)
    assert result["refused"] is True
    assert result["out_of_scope"]["id"] == "price"
    assert "нет ответа" in result["answer"].lower()
    assert result["records_found"] == 0


def test_logistics_question_is_refused_as_out_of_scope():
    assert R.out_of_scope("как записаться на приём к нефрологу")["id"] == "logistics"
    assert R.out_of_scope("оформить квоту на обследование")["id"] == "logistics"


def test_clinical_question_is_not_marked_out_of_scope():
    """Проверка области не должна отбрасывать настоящие клинические вопросы."""
    for question in (
        "метформин первая линия при сахарном диабете 2 типа",
        "влияние статинов на когнитивные функции у пациентов старше 80 лет",
        "доза метформина при снижении СКФ пересмотр",
        "что известно о риске переломов на ингибиторах протонной помпы",
    ):
        assert R.out_of_scope(question) is None, question


def test_out_of_scope_answer_names_the_reason():
    result = R.answer_with_rag("сколько стоит метформин", date_from=date(2020, 1, 1), date_to=date(2025, 1, 1), use_llm=False, offline=True)
    assert result["is_refusal"] is True
    assert "цена и наличие" in result["answer"]
    assert not result["llm_used"]
    assert result["answer_trusted"] is False
