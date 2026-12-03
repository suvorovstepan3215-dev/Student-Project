"""Пресеты: метрики, которые управляют показом, и то, что они действительно меняют.

Соблазн сделать «настройку» — это когда число в конфиге меняется, а выдача нет.
Здесь проверяется именно поведение: пресет обязан изменить бюджет, предел числа
фрагментов и порог отказа, а релизные значения обязаны совпадать с release.yaml.
"""

import sys
from datetime import date
from pathlib import Path

import pytest
import yaml

PROJECT = Path(__file__).resolve().parents[1]
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

import evidence_rag  # noqa: E402

DAY = date(2026, 1, 1)
RELEASE = yaml.safe_load((PROJECT.parent / "governance" / "release.yaml").read_text(encoding="utf-8"))


# ------------------------------------------------------------------ контракт
def test_three_presets_exist_with_distinct_values():
    assert set(evidence_rag.PRESETS) == {"strict", "balanced", "broad"}
    # Порядок по названию: строгий → сбалансированный → широкий. Порог падает,
    # бюджет растёт. Сравниваем по именам, а не по порядку словаря: иначе тест
    # проверяет порядок вставки, а не смысл.
    thresholds = [evidence_rag.PRESETS[name]["refusal_threshold"] for name in ("strict", "balanced", "broad")]
    budgets = [evidence_rag.PRESETS[name]["budget"] for name in ("strict", "balanced", "broad")]
    assert thresholds == sorted(thresholds, reverse=True), "строгий обязан иметь самый высокий порог"
    assert budgets == sorted(budgets), "широкий обязан иметь самый большой бюджет"
    assert evidence_rag.DEFAULT_PRESET == "balanced"


def test_balanced_matches_the_release_file():
    """Если «сбалансированный» разойдётся с релизом, отчёты перестанут сходиться."""
    balanced = evidence_rag.PRESETS["balanced"]
    assert balanced["refusal_threshold"] == RELEASE["thresholds"]["refusal_support_min"]
    assert balanced["budget"] == RELEASE["components"]["index"]["budget_chars"]
    assert balanced["max_fragments"] == RELEASE["components"]["index"]["max_fragments"]


def test_unknown_preset_is_refused_not_silently_defaulted():
    with pytest.raises(ValueError) as error:
        evidence_rag.resolve_preset("wide")
    assert "Неизвестный пресет" in str(error.value)


def test_preset_carries_its_name_into_the_result():
    settings = evidence_rag.resolve_preset("strict")
    assert settings["name"] == "strict" and settings["label"]


# --------------------------------------------------------------- поведение
def test_preset_changes_the_context_that_reaches_the_model():
    results = {
        name: evidence_rag.retrieve_fragments(
            evidence_rag.DEMO_RAG_QUESTION, date_from=DAY, date_to=DAY, offline=True, preset=name
        )
        for name in ("strict", "balanced", "broad")
    }
    for name, result in results.items():
        context = result["context"]
        assert context["preset"] == name
        assert context["budget_chars"] == evidence_rag.PRESETS[name]["budget"]
        assert context["max_fragments"] == evidence_rag.PRESETS[name]["max_fragments"]
        # Израсходованный бюджет не может быть больше объявленного.
        assert context["used_chars"] <= context["budget_chars"]
    assert results["strict"]["context"]["budget_chars"] < results["broad"]["context"]["budget_chars"]
    assert len(results["strict"]["fragments"]) <= evidence_rag.PRESETS["strict"]["max_fragments"]


def test_strict_preset_refuses_what_balanced_answers(monkeypatch):
    """Порог — не подпись в интерфейсе: при 0.5 тот же ответ становится отказом."""
    fragments = [
        {
            "rank": 1,
            "id": "pmid:1#1",
            "title": "Metformin in type 2 diabetes",
            "text": "Metformin lowers HbA1c in type 2 diabetes. Renal function matters.",
            "source": "pubmed",
            "published": "2024-01-01",
            "url": "",
            "bm25_rank": 1,
            "dense_rank": 1,
        }
    ]
    monkeypatch.setattr(evidence_rag, "build_index", lambda records: _StubIndex(fragments))
    monkeypatch.setattr(evidence_rag, "detect_drug_entities", lambda question: [])
    monkeypatch.setattr(evidence_rag, "resolve_term_class", lambda question: [])
    # Опора считается по всем терминам запроса: одно совпадение из трёх — 0.33.
    # Это ниже порога строгого пресета (0.5) и выше широкого (0.25), поэтому
    # один и тот же найденный фрагмент даёт отказ и ответ соответственно.
    monkeypatch.setattr(
        evidence_rag,
        "build_query_terms",
        lambda question, entities: ["metformin", "nonexistent", "alsomissing"],
    )

    # Вопрос должен содержать понятие, которого в фрагменте нет: отказ теперь
    # требует провала ОБОИХ сигналов (слова и понятия). Если понятий не
    # распознано вовсе, второго сигнала нет, и решает только лексика — такой
    # случай проверяется отдельно ниже.
    # Пресет не может перебить потерю темы: если обязательное понятие («падения»,
    # «беременность») не найдено, это «ответа нет» при любом бюджете. Поэтому
    # отказ проверяется на квалификаторе: тема (метформин) есть, детали — нет.
    question = "метформин и риск"
    strict = evidence_rag.retrieve_fragments(question, date_from=DAY, date_to=DAY, offline=True, preset="strict")
    broad = evidence_rag.retrieve_fragments(question, date_from=DAY, date_to=DAY, offline=True, preset="broad")
    assert strict["support"] == broad["support"] == 0.333
    assert strict["refused"] is True
    assert broad["refused"] is False
    # Причина отказа называет оба порога: по одному решению уже не принимается.
    assert "50%" in strict["refusal_reason"]
    assert "75%" in strict["refusal_reason"]


def test_refusal_needs_both_signals_to_fail(monkeypatch):
    """Один проваленный сигнал — ещё не отказ.

    Смысл правила: на английском корпусе русский вопрос почти не совпадает по
    словам, но понятия те же. Отказ по одной лексике отклонял такие вопросы
    из-за языка, а не из-за отсутствия ответа.
    """
    fragment = {
        "id": "x#1",
        "text": "Strict sodium restriction reduced hospitalisation in heart failure.",
        "title": "Sodium restriction in heart failure",
        "source": "pubmed",
        "published": "2024-01-01",
        "url": "",
        "bm25_rank": 1,
        "dense_rank": 1,
    }

    class _Index:
        chunks = [fragment]

        def select(self, query, *, top=8, budget=4000, max_chunks=12):
            return [dict(fragment)]

    monkeypatch.setattr(evidence_rag, "build_index", lambda records: _Index())
    monkeypatch.setattr(evidence_rag, "detect_drug_entities", lambda question: [])
    monkeypatch.setattr(evidence_rag, "resolve_term_class", lambda question: [])
    # Лексика провалится (терминов нет в тексте), а понятия «соль»,
    # «госпитализация», «сердечная недостаточность» — есть.
    monkeypatch.setattr(
        evidence_rag,
        "build_query_terms",
        lambda question, entities: ["nonexistent", "alsomissing"],
    )
    result = evidence_rag.retrieve_fragments(
        "насколько снизился риск госпитализации при ограничении соли",
        date_from=DAY,
        date_to=DAY,
        offline=True,
        preset="balanced",
    )
    assert result["support"] == 0.0, "лексический сигнал провален"
    assert result["concept_support"]["score"] > 0.5, "а понятия вопроса в тексте есть"
    assert result["refused"] is False, "отказ по одному сигналу — отказ из-за языка"


class _StubIndex:
    """Минимальный индекс: select возвращает заранее заданные фрагменты."""

    def __init__(self, fragments):
        self.chunks = fragments
        self._fragments = fragments

    def select(self, query, *, top=8, budget=4000, max_chunks=12):
        return [dict(item) for item in self._fragments[:top]]


def test_answer_with_rag_passes_the_preset_through(monkeypatch):
    seen = {}

    def fake_retrieve(question, **kwargs):
        seen.update(kwargs)
        return {
            "question": question,
            "query_terms": [],
            "fragments": [],
            "records_found": 0,
            "chunks_indexed": 0,
            "context": {"preset": kwargs.get("preset")},
            "support": 0.0,
            "refused": False,
            "warnings": [],
            "errors": [],
            "not_checked": [],
            "entities": [],
            "found_records": [],
            "offline": True,
        }

    monkeypatch.setattr(evidence_rag, "retrieve_fragments", fake_retrieve)
    result = evidence_rag.answer_with_rag("вопрос", date_from=DAY, date_to=DAY, use_llm=False, preset="broad")
    assert seen["preset"] == "broad"
    assert result["context"]["preset"] == "broad"
