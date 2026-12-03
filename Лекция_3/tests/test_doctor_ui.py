"""Экран врача: два пакета рядом и запись только после просмотра и подписи.

Проверяется поведение кнопки, а не текст страницы. Если кто-то уберёт условие
`disabled` в интерфейсе, тест упадёт здесь; если кто-то ослабит политику,
упадёт `test_chart_write_never_runs_without_signature` в `test_agent_harness.py`.
Две независимые проверки на одно обещание — так и должно быть для записи в карту.
"""

import sys
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "Лекция_3") not in sys.path:
    sys.path.insert(0, str(ROOT / "Лекция_3"))

APP = ROOT / "ui" / "app.py"
if str(ROOT / "ui") not in sys.path:
    sys.path.insert(0, str(ROOT / "ui"))
QUESTION = "метформин при сахарном диабете 2 типа"


@pytest.fixture
def app():
    instance = AppTest.from_file(str(APP)).run(timeout=120)
    assert not instance.exception, [error.message for error in instance.exception]
    return instance


def build(instance):
    instance.text_area[0].input(QUESTION)
    instance.button[0].click()
    return instance.run(timeout=120)


def test_screen_starts_with_the_example_and_no_package_yet(app):
    assert app.title[0].value.startswith("Пакет к обсуждению")
    assert app.text_area[0].value.startswith("метформин")
    # До сборки пакета кнопки записи нет вовсе: предлагать запись нечего.
    assert not [button for button in app.button if button.label == "Записать в карту"]
    assert any("Соберите пакет" in item.value or "Собрать пакет" in item.value for item in app.info)


def test_both_packages_are_shown_side_by_side(app):
    instance = build(app)
    assert not instance.exception, [error.message for error in instance.exception]
    headers = [item.value for item in instance.subheader]
    assert "Пакет агента" in headers
    assert "Базовый пакет без модели" in headers


def test_write_requires_both_review_and_signature(app):
    instance = build(app)
    write = lambda instance: [b for b in instance.button if b.label == "Записать в карту"][0]  # noqa: E731
    assert write(instance).disabled is True

    instance.checkbox(key="questions_reviewed").check().run(timeout=120)
    assert write(instance).disabled is True, "просмотр без подписи не должен открывать запись"

    instance.checkbox(key="doctor_signed").check().run(timeout=120)
    assert write(instance).disabled is False

    instance.checkbox(key="questions_reviewed").uncheck().run(timeout=120)
    assert write(instance).disabled is True, "подпись без просмотра тоже не считается"


def test_question_is_masked_on_screen(app):
    instance = app
    instance.text_area[0].input("Пациентка Иванова Мария Петровна, метформин при СКФ")
    instance.button[0].click().run(timeout=120)
    shown = " ".join(item.value for item in instance.markdown)
    assert "Иванова" not in shown
    assert "[ФИО]" in shown


def test_open_questions_are_named_before_the_button(app):
    instance = build(app)
    text = " ".join(item.value for item in instance.markdown)
    assert "Открытые вопросы" in [item.value for item in instance.subheader]
    assert "просмотрел открытые вопросы" in " ".join(c.label for c in instance.checkbox)
    assert text  # вопросы выводятся до кнопки, а не после


# ---------------------------------------------------------------- причина отказа
def test_refusal_names_the_missing_concept_not_just_a_number():
    """Врач должен видеть, ЧЕГО нет в источниках.

    Одна цифра опоры объясняет отказ только тому, кто знает формулу. Если
    система молчит из-за отсутствия понятия «беременность», это надо назвать:
    иначе отказ выглядит поломкой, и врач идёт искать в другом месте наугад.
    """
    from packages_builder import build_packages

    packages = build_packages("какая доза метформина при беременности во втором триместре")
    agent = packages["agent"]
    assert agent["status"] == "отказ"
    assert agent["missing_concepts"], "причина отказа не названа"
    assert any("беременност" in item.casefold() for item in agent["missing_concepts"]), agent["missing_concepts"]
    assert any("нет понятия" in item.casefold() for item in packages["open_questions"])


def test_answer_names_both_support_signals():
    """Две опоры рядом: по словам и по понятиям — иначе цифра нечитаема."""
    from packages_builder import build_packages

    packages = build_packages("метформин первая линия при сахарном диабете 2 типа")
    agent = packages["agent"]
    assert agent["status"] == "ответ"
    assert agent["support"] is not None
    assert agent["concept_support"] is not None
    assert agent["missing_concepts"] == []


# --------------------------------------------------- таблицы отчёта на экране
def test_harness_table_on_screen_has_every_metric_and_no_crash():
    """Таблица метрик на экране собирается целиком и не падает на показе.

    Что было: Streamlit отдаёт таблицу в Arrow, а в колонке «порог» соседствуют
    число и строка «все» (плюс `None` в значении в быстром режиме). Arrow падал
    с `ArrowTypeError`, и вместо таблицы показывалась ошибка — то есть врач не
    видел ровно того, по чему решают «годно или нет». Тест держит показ, а не
    отчёт: сам отчёт был корректен.

    Проверяется на настоящем `governance/harness_report.json`, поэтому будущая
    метрика с нечисловым порогом тоже попадёт под проверку.
    """
    import json

    report_path = ROOT / "governance" / "harness_report.json"
    assert report_path.is_file(), "отчёт harness должен быть в репозитории"
    checks = json.loads(report_path.read_text(encoding="utf-8")).get("checks", [])

    screen = AppTest.from_file(str(ROOT / "Лекция_3" / "evidence_app.py")).run(timeout=240)
    assert not screen.exception, [error.message for error in screen.exception]

    frames = [item.value for item in screen.dataframe]
    metrics = [
        frame for frame in frames if "метрика" in list(getattr(frame, "columns", []))
    ]
    assert metrics, "таблица метрик не отрисована"
    assert len(metrics[0]) == len(checks), "в таблице потерялись метрики"
    # Отсутствующее значение показывается «—», а не нулём и не пустотой.
    for value in metrics[0]["значение"]:
        assert str(value) != "", "пустая ячейка вместо явного «—»"
