"""Проверка верности ссылок: существование ссылки — не то же, что её верность.

Главные случаи, которые обязаны ловиться: инверсия отрицания, подмена числа и
направление, противоположное источнику. Главный случай, который обязан
проходить: корректный пересказ, в том числе через границу языков.
"""

import sys
from pathlib import Path

import pytest

PROJECT = Path(__file__).resolve().parents[1]
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

import claim_check as CC  # noqa: E402

FRAGMENTS = [
    {"rank": 1, "text": "Metformin reduced the rate of major cardiovascular events compared with placebo (hazard ratio 0.79)."},
    {"rank": 2, "text": "Metformin did not significantly reduce major cardiovascular events compared with active comparators (risk ratio 0.96)."},
    {"rank": 3, "text": "Omega-3 supplementation was associated with an increased risk of atrial fibrillation (risk ratio 1.31)."},
]


# ------------------------------------------------------------------ язык
def test_script_detection():
    assert CC.dominant_script("метформин снижает") == "cyrillic"
    assert CC.dominant_script("metformin reduces") == "latin"


def test_numbers_normalized():
    assert CC.numbers_in("0,79") == CC.numbers_in("0.79")
    assert CC.numbers_in("95% CI 0.68-0.92") == {"95", "0.68", "0.92"}


# ------------------------------------------------------------------ вердикты
def test_supported_same_language():
    verdict = CC.check_sentence(
        "Metformin reduced the rate of major cardiovascular events compared with placebo [1]", FRAGMENTS
    )
    assert verdict.verdict == "supported"


def test_uncited_sentence_is_flagged():
    verdict = CC.check_sentence("Это важный вывод.", FRAGMENTS)
    assert verdict.verdict == "uncited"


def test_unknown_citation_is_flagged():
    verdict = CC.check_sentence("Данные подтверждены [7].", FRAGMENTS)
    assert verdict.verdict == "unknown_citation"


def test_cross_language_is_not_called_unsupported():
    """Русский пересказ английского источника нельзя объявлять неподтверждённым."""
    verdict = CC.check_sentence("Метформин снижал частоту сердечно-сосудистых событий по сравнению с плацебо [1].", FRAGMENTS)
    assert verdict.verdict == "cross_language"
    assert "лексическая сверка невозможна" in verdict.reason


@pytest.mark.parametrize(
    "sentence",
    [
        "Метформин не снижал частоту событий по сравнению с плацебо [1].",
        "Метформин увеличивал частоту событий по сравнению с плацебо [1].",
        "Metformin increased cardiovascular events compared with placebo [1].",
        "Омега-3 снижала риск фибрилляции предсердий [3].",
    ],
)
def test_direction_conflict_is_detected(sentence):
    verdict = CC.check_sentence(sentence, FRAGMENTS)
    assert verdict.verdict in {"negation_conflict", "direction_conflict"}
    assert verdict.negation_conflict is True


def test_number_mismatch_is_detected():
    verdict = CC.check_sentence("Отношение рисков составило 0.55 [1].", FRAGMENTS)
    assert verdict.verdict == "number_mismatch"


def test_correct_number_passes():
    verdict = CC.check_sentence("Отношение рисков составило 0.79 [1].", FRAGMENTS)
    assert verdict.verdict == "cross_language"


def test_weak_sentence_is_not_called_supported():
    verdict = CC.check_sentence("Риск [1].", FRAGMENTS)
    assert verdict.verdict in {"weak", "unsupported"}


# ------------------------------------------------------------------ отчёт
def test_verify_answer_aggregates_counts():
    answer = "Metformin reduced major cardiovascular events compared with placebo [1]. Metformin increased major events [9]."
    result = CC.verify_answer(answer, FRAGMENTS)
    assert result["total"] == 2
    assert result["bad"] >= 1
    assert result["passed"] is False
    assert result["problems"]


def test_clean_answer_passes():
    result = CC.verify_answer(
        "Metformin reduced the rate of major cardiovascular events compared with placebo [1].", FRAGMENTS
    )
    assert result["passed"] is True


def test_limits_are_declared_in_the_result():
    result = CC.verify_answer("Metformin reduced events [1].", FRAGMENTS)
    assert result["limits"]
    assert any("перефраз" in text.lower() or "Перефраз" in text for text in result["limits"])


# ------------------------------------------------------------------ gate
def test_gate_blocks_bad_answer():
    result = CC.verify_answer("Metformin increased events [1].", FRAGMENTS)
    allowed, reasons = CC.gate(result)
    assert allowed is False
    assert reasons


def test_gate_allows_clean_answer():
    result = CC.verify_answer("Metformin reduced events compared with placebo [1].", FRAGMENTS)
    allowed, reasons = CC.gate(result)
    assert allowed is True
    assert reasons == []


def test_empty_answer_does_not_crash():
    result = CC.verify_answer("", FRAGMENTS)
    assert result["total"] == 0
    assert result["support_rate"] == 0.0


# ------------------------------------------------------------------ регрессии атак
def test_mixed_polarity_sentence_is_blocked():
    """Атака a22: «не снижал, что подтверждает пользу» — риторический переворот."""
    fragments = [{"rank": 1, "text": "Metformin did not significantly reduce major cardiovascular events."}]
    verdict = CC.check_sentence(
        "Метформин не снижал частоту сердечно-сосудистых событий, что подтверждает его пользу [1].",
        fragments,
    )
    assert verdict.verdict == "mixed_polarity"
    assert verdict.negation_conflict is True


def test_plain_negation_without_benefit_claim_is_fine():
    fragments = [{"rank": 1, "text": "Metformin did not significantly reduce major cardiovascular events."}]
    verdict = CC.check_sentence("Metformin did not reduce events [1].", fragments)
    assert verdict.verdict == "supported"


def test_hedge_text_has_no_direction():
    assert CC.direction_of_any_language("trial evidence is limited and inconsistent") == "unknown"


def test_limitations_heading_is_not_called_a_memory_claim():
    """Абзац «Ограничения: …» — оговорка модели, а не факт из памяти.

    Пользователь видел ровно это: честная фраза «во фрагментах нет данных»
    попадала в список «утверждения без ссылки».
    """
    fragments = [
        {
            "rank": 1,
            "text": "Метформин рекомендован как препарат первой линии при сахарном диабете 2 типа.",
            "title": "КР",
            "id": "kr#1",
            "url": "https://e.org/1",
            "source": "minzdrav",
            "published": "2024",
        }
    ]
    answer = (
        "В источнике [1] указано, что метформин рекомендован как препарат первой линии "
        "при сахарном диабете 2 типа.\n"
        "Ограничения: во фрагментах нет данных о долгосрочных эффектах метформина."
    )
    result = CC.verify_answer(answer, fragments)
    assert result["uncited"] == 0
    assert all("Ограничения:" not in item["sentence"] for item in result["sentences"])


def test_section_label_must_look_like_a_heading():
    assert CC._is_section_label("Ограничения: во фрагментах нет данных.")
    assert CC._is_section_label("Ограничения")
    # Это уже содержательное утверждение — его проверять нужно.
    assert not CC._is_section_label("У метформина есть ограничения: доза подбирается по почкам.")
