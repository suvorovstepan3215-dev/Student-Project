"""Сложный набор: то, что нельзя насытить, и правило отказа на двух наборах."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
LECTURE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LECTURE))

import eval_hard  # noqa: E402
import eval_retrieval  # noqa: E402


@pytest.fixture(scope="module")
def report() -> dict:
    return eval_hard.evaluate(k=5)


# --------------------------------------------------------------- набор не насыщен
def test_hard_set_is_not_saturated_like_the_easy_one(report):
    """Главная причина, по которой набор появился.

    На лёгком наборе 9 фрагментов, и случайная четвёрка попадает в цель почти в
    половине случаев — recall 1.000 там ничего не проверяет. Здесь случайная
    выдача даёт мало, а метрика ранга оставляет место для роста.
    """
    board = report["scoreboard"]
    assert board["fragments"] >= 20
    assert board["random_recall_at_k"] < 0.4
    # Если MRR станет 1.0, набор снова насытился — это сигнал, а не успех.
    assert report["rank"]["mrr_at_k"] < 0.95, "набор насытился: MRR 1.0 не измеряет ранг"
    assert report["rank"]["hit_at_1"] < 0.95, "всё на первом месте — метрика выродилась"


def test_rank_metrics_are_reported_not_just_recall(report):
    """recall@k не отличает «первым» от «пятым» — для врача это разные ответы."""
    rank = report["rank"]
    assert rank["hit_at_1"] <= rank["hit_at_3"] <= rank["recall_at_k"]
    assert 0 < rank["mrr_at_k"] <= 1
    assert rank["by_type"], "разбивка по типам вопросов должна быть"


# --------------------------------------------------------------- отказ
def test_refusal_is_decided_by_both_signals():
    """Один проваленный сигнал — не отказ: иначе отказ получается из-за языка."""
    from evidence_rag import refusal_decision

    # Русский вопрос по английскому фрагменту: слова не совпадают, понятия — да.
    fragments = [
        {
            "id": "x#1",
            "title": "Sodium restriction in heart failure",
            "text": "Strict sodium restriction reduced hospitalisation for heart failure.",
        }
    ]
    decision = refusal_decision(fragments, "ограничение соли при сердечной недостаточности", query_terms=["nonexistent"])
    assert decision["lexical"] == 0.0, "лексический сигнал провален"
    assert decision["concepts"] > 0.5, "понятия вопроса в тексте есть"
    assert decision["refused"] is False


def test_refusal_triggers_only_when_nothing_matches():
    from evidence_rag import refusal_decision

    fragments = [{"id": "x#1", "title": "Vitamin D and falls", "text": "Vitamin D reduced falls."}]
    decision = refusal_decision(fragments, "доза метформина при беременности", query_terms=["metformin", "pregnancy"])
    assert decision["lexical"] < 0.35
    assert decision["concepts"] == 0.0
    assert decision["refused"] is True


def test_eval_uses_the_same_refusal_rule_as_production():
    """Оценка не должна мерить своё правило.

    Пока правило было записано дважды, отчёт и поведение расходились — и это
    худший вид ошибки в метриках: цифра есть, а проверки нет.
    """
    import inspect

    import evidence_rag

    source = inspect.getsource(eval_retrieval.support_scores)
    assert "refusal_decision" in source, "оценка обязана вызывать боевое правило"
    assert "concept_threshold" in inspect.signature(evidence_rag.refusal_decision).parameters


def test_false_refusal_is_bounded_even_though_recall_coverage_is_low(report):
    """Ложный отказ — главный риск правила: он прячет ответ, который есть."""
    refusal = report["refusal"]
    assert refusal["false_refusal_rate"] <= 0.15, (
        f"ложных отказов {refusal['false_refusal_rate']:.0%}: {refusal['wrongly_refused_ids']}"
    )


# --------------------------------------------------------------- редакции и доказательства
def test_retired_editions_never_reach_the_context(report):
    """Отозванную редакцию нельзя цитировать, даже если она совпадает точнее."""
    assert report["editions"]["leaks"] == 0, report["editions"]["leaked_ids"]


def test_evidence_substitution_is_measured_and_declared(report):
    """Подмена доказательства считается и попадает в отчёт поимённо.

    Ноль здесь не цель: ноль означал бы, что метрика ничего не находит. Нужно,
    чтобы она находила и называла — иначе о подмене узнают на защите.
    """
    evidence = report["evidence"]
    assert isinstance(evidence["substitutions"], int)
    assert len(evidence["substituted_ids"]) == evidence["substitutions"]


def test_design_detection_prefers_stronger_evidence():
    assert eval_hard.design_of("A meta-analysis of 14 randomized trials") == "meta_analysis"
    assert eval_hard.design_of("In this randomized trial of 4200 patients") == "rct"
    assert eval_hard.design_of("In a cohort of 12000 patients") == "observational"
    assert eval_hard.design_of("Набор продолжается. Результаты не опубликованы.") == "no_results"


def test_labels_are_internally_consistent():
    """Метка не может ссылаться на фрагмент, которого нет в корпусе.

    Отозванные редакции проверяются отдельно: в индексе их нет по построению,
    поэтому «эталон» и «не должно быть в выдаче» — разные множества.
    """
    from evidence_index import build_index, chunk_document

    data = eval_hard.load_set()
    known = {chunk.id for chunk in build_index(data["records"]).chunks}
    everything = {
        chunk.id for record in data["records"] for chunk in chunk_document(record)
    }
    for question in data["questions"]:
        for gold in question.get("gold") or []:
            assert gold in known, f"{question['id']}: эталона {gold} нет в индексе"
        for deleted in question.get("deleted") or []:
            assert deleted in everything, f"{question['id']}: нет фрагмента {deleted}"
            assert deleted not in known, (
                f"{question['id']}: {deleted} помечен отозванным, но попал в индекс"
            )
        if question.get("gold"):
            assert question.get("type") != "unanswerable"
        else:
            assert question.get("type") == "unanswerable"
