"""Контракты передачи: пакет по схеме, карточка идемпотентна, отказ — данные.

Проверяется главное правило лекции 15–16: вверх идёт артефакт по схеме со
ссылками, а повторная доставка не должна ничего менять. Тест на дубль важнее
остальных: именно двойная запись — то, чего в пилоте боятся больше всего.
"""

import json
import sys
from pathlib import Path

import pytest

PROJECT = Path(__file__).resolve().parents[1]
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

import handoff  # noqa: E402


def sample_card(**overrides):
    base = dict(
        task_id="task-1",
        context_id="ctx-1",
        patient_ref="P-0042",
        collected_at="2026-10-02",
        received_at="2026-10-03",
        creatinine_umol_l=124,
    )
    base.update(overrides)
    return handoff.lab_card(**base)


# ---------------------------------------------------------------- пакет
def test_package_matches_its_contract():
    package = handoff.demo()["package"]
    assert handoff.validate_package(package) == []


def test_package_masks_names_in_question_and_fragments():
    package = handoff.build_package(
        case_id="P-0042",
        question="пациентка Иванова Мария Петровна, креатинин",
        answer="Иванова М.П. — контроль креатинина",
        fragments=[{"n": 1, "id": "k#1", "title": "Иванова Мария", "source": "minzdrav", "text": "Иванова Мария Петровна, креатинин 124"}],
    )
    text = json.dumps(package, ensure_ascii=False)
    assert "Иванова" not in text
    assert "[ФИО]" in text


def test_package_without_open_questions_still_valid():
    package = handoff.build_package(case_id="P-0042", question="метформин", answer="ответ", fragments=[])
    assert package["open_questions"] == []
    assert handoff.validate_package(package) == []


def test_extra_field_breaks_the_contract():
    package = handoff.demo()["package"]
    assert handoff.validate_package({**package, "free_text": "пересказ"}) != []


def test_clinical_advice_flag_cannot_be_removed():
    package = handoff.demo()["package"]
    assert handoff.validate_package({**package, "not_clinical_advice": False}) != []


def test_building_invalid_package_raises():
    with pytest.raises(ValueError):
        handoff.build_package(case_id="X", question="q", answer="a", fragments=[], status="клинический совет")


def test_digest_changes_when_answer_changes():
    first = handoff.build_package(case_id="P-0042", question="q", answer="первый", fragments=[])
    second = handoff.build_package(case_id="P-0042", question="q", answer="второй", fragments=[])
    assert handoff.package_digest(first) != handoff.package_digest(second)
    assert handoff.package_digest(first) == handoff.package_digest(first)


# ---------------------------------------------------------------- карточка
def test_lab_card_matches_its_contract():
    assert handoff.validate_lab_card(sample_card()) == []


def test_lab_card_requires_unit():
    card = sample_card()
    del card["analytes"][0]["unit"]
    assert handoff.validate_lab_card(card) != []


def test_lab_card_rejects_patient_name_instead_of_ref():
    card = sample_card(patient_ref="Иванова Мария")
    assert handoff.validate_lab_card(card) != []


def test_lab_card_rejects_unknown_state():
    card = sample_card(history=["SUBMITTED", "ПРИНЯТО"])
    assert handoff.validate_lab_card(card) != []


# ---------------------------------------------------------------- идемпотентность
def test_duplicate_delivery_changes_nothing():
    store = handoff.LabStore()
    card = sample_card()
    first = store.apply(card)
    second = store.apply(card)
    assert first.applied is True
    assert second.applied is False
    assert second.duplicate is True
    assert len(store) == 1


def test_newer_version_replaces_older():
    store = handoff.LabStore()
    store.apply(sample_card())
    result = store.apply(sample_card(version=2, received_at="2026-10-06"))
    assert result.applied is True
    assert store.get("task-1")["version"] == 2


def test_rollback_to_older_version_is_refused():
    store = handoff.LabStore()
    store.apply(sample_card(version=2))
    result = store.apply(sample_card(version=1))
    assert result.applied is False
    assert result.duplicate is False
    assert store.get("task-1")["version"] == 2, "откат не должен менять карточку"


def test_invalid_card_is_not_stored():
    store = handoff.LabStore()
    card = sample_card()
    del card["analytes"]
    result = store.apply(card)
    assert result.applied is False
    assert result.problems
    assert len(store) == 0


# ---------------------------------------------------------------- отказ как данные
def test_stale_card_becomes_an_open_question_not_a_silent_fact():
    questions = handoff.collect_open_questions({"open_questions": []}, sample_card(stale=True))
    assert any("устарел" in item for item in questions)


def test_duplicate_delivery_is_named_in_open_questions():
    questions = handoff.collect_open_questions({"open_questions": []}, sample_card(duplicate_of="task-0"))
    assert any("повторно" in item for item in questions)


def test_mixed_units_are_named_not_compared_silently():
    card = sample_card()
    card["analytes"].append({"code": "creatinine", "value": 1.4, "unit": "мг/дл"})
    questions = handoff.collect_open_questions({"open_questions": []}, card)
    assert any("единиц" in item for item in questions)


def test_open_questions_are_deduplicated():
    questions = handoff.collect_open_questions({"open_questions": ["устарел"]}, sample_card(stale=True))
    assert len(questions) == len(set(questions))
