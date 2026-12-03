"""Приоритет доказательства: одно правило для поиска и оценки."""

from __future__ import annotations

import inspect
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import eval_hard  # noqa: E402
import study_design  # noqa: E402


def test_design_is_recognised_from_text_not_from_a_field():
    assert study_design.design_of("A meta-analysis of 14 randomized trials") == "meta_analysis"
    assert study_design.design_of("In this randomized trial of 4200 patients") == "rct"
    assert study_design.design_of("In a cohort of 12000 patients") == "observational"
    assert study_design.design_of("Five cases of ketoacidosis: case series") == "weak"
    assert study_design.design_of("Рандомизированное исследование") == "rct"


def test_protocol_without_results_outranks_any_design():
    """Протокол без результатов — не доказательство, каким бы ни был дизайн.

    Даже если в тексте стоит «randomized», результаты не опубликованы, и
    ставить такой фрагмент выше завершённого РКИ нельзя.
    """
    assert study_design.design_of("Набор продолжается. Результаты не опубликованы.") == "no_results"
    assert study_design.design_of("Randomized trial, results not yet published") == "no_results"
    assert study_design.STRENGTH["no_results"] < study_design.STRENGTH["observational"]


def test_rerank_puts_stronger_evidence_first_but_keeps_links():
    fragments = [
        {"id": "a", "title": "Protocol", "text": "Набор продолжается. Результаты не опубликованы."},
        {"id": "b", "title": "In a cohort of 12000", "text": "Observational cohort."},
        {"id": "c", "title": "In a randomized trial", "text": "Randomized trial."},
    ]
    ordered = study_design.rerank(fragments, "снижает ли препарат риск событий")
    assert [item["id"] for item in ordered] == ["c", "b", "a"]
    # Ничего не потеряно и не добавлено: это перестановка, а не фильтр.
    assert {item["id"] for item in ordered} == {"a", "b", "c"}


def test_rerank_is_stable_within_one_design():
    """При равном дизайне сохраняется порядок поиска — он уже отсортирован."""
    fragments = [
        {"id": "x1", "title": "Cohort one", "text": "cohort"},
        {"id": "x2", "title": "Cohort two", "text": "cohort"},
    ]
    assert [item["id"] for item in study_design.rerank(fragments, "снижает ли риск")] == ["x1", "x2"]


def test_detail_question_is_not_reranked():
    """На вопрос «какой исход первичный» сильное исследование не лучше слабого."""
    assert study_design.is_effect_question("снижает ли метформин события") is True
    assert study_design.is_effect_question("какой исход был первичным") is False
    fragments = [{"id": "a", "title": "In a cohort", "text": "cohort"}, {"id": "b", "title": "In a trial", "text": "randomized"}]
    assert study_design.rerank(fragments, "какой исход был первичным") == fragments


def test_evaluation_and_retrieval_share_the_rule():
    """Третье расхождение оценки с боевым путём не должно случиться.

    Правило дизайна раньше жило только в `eval_hard`. Тест падает, если в
    оценке снова появится своя копия.
    """
    import evidence_rag

    source = inspect.getsource(eval_hard)
    assert "def design_of(" not in source, "в оценке снова своя копия правила"
    assert "study_design" in source
    search_source = inspect.getsource(evidence_rag.retrieve_fragments)
    assert "rerank" in search_source, "боевой поиск не применяет приоритет доказательства"
