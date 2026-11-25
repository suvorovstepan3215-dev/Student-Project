import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))

from evidence_labels import (  # noqa: E402
    article_type_ru,
    intervention_type_ru,
    source_status_ru,
    study_phase_ru,
    study_type_ru,
    trial_status_ru,
)


def test_registry_codes_are_displayed_in_russian():
    assert trial_status_ru("RECRUITING") == "Набор участников"
    assert trial_status_ru("COMPLETED") == "Завершено"
    assert study_type_ru("INTERVENTIONAL") == "Интервенционное исследование"
    assert study_phase_ru("PHASE2, PHASE3") == "Фаза 2, Фаза 3"
    assert intervention_type_ru("DRUG") == "Лекарственный препарат"
    assert article_type_ru("Randomized Controlled Trial") == "Рандомизированное контролируемое исследование"


def test_unknown_codes_are_labelled_in_russian_instead_of_silently_transliterated():
    assert trial_status_ru("NEW_STATUS") == "Другое значение из реестра (NEW_STATUS)"
    assert source_status_ru("partial") == "получен частичный ответ"
    assert source_status_ru("error") == "ошибка"
