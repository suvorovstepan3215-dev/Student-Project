"""Связка интерфейс → база → harness: то, что нельзя проверить по частям.

По отдельности всё уже проверено: скиллы работают, база пишет, harness считает.
Здесь проверяется, что они соединены — что запрос врача доходит до таблицы
`traces`, что отчёт harness складывается из тех же чисел, и что подпись врача
привязывается к конкретному прогону, а не к «последнему на экране».
"""

import sys
from pathlib import Path

import pytest

PROJECT = Path(__file__).resolve().parents[1]
ROOT = PROJECT.parent
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

import store  # noqa: E402

RUN_ENV = {"TRACKER_DATA_DIR": None}


@pytest.fixture()
def app(monkeypatch, tmp_path):
    """Приложение с отдельным каталогом данных: чужая история и база не читаются.

    DATA_DIR читается `store` при импорте, а не при каждом вызове, поэтому
    подменяется сам модуль. Иначе тест писал бы в рабочий каталог проекта —
    и проверять «в базе один прогон» было бы нечего.
    """
    import streamlit as st
    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("TRACKER_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(store, "DATA_DIR", tmp_path)
    # `cache_resource` живёт на процесс: без сброса второй тест получил бы
    # состояние базы из первого tmp_path и писал бы в чужой каталог.
    st.cache_resource.clear()
    # `app.py` добавляет `practical2` и `Лекция_3` в sys.path, и после этого
    # `from tools import ...` может указывать на чужую копию (в practical2 свой
    # tools/mcp_config.py). Путь восстанавливается, чтобы тест не менял
    # поведение остальных тестов в том же процессе.
    before = list(sys.path)
    try:
        instance = AppTest.from_file(str(ROOT / "app.py"), default_timeout=120).run(timeout=180)
    finally:
        sys.path[:] = before
    assert not instance.exception, [error.message for error in instance.exception]
    return instance


def ask(app, question="Где обсуждается оценка функции почек перед началом терапии метформином?"):
    app.text_area(key="rag_question").set_value(question)
    app.checkbox(key="rag_offline").set_value(True)
    app.button(key="run_rag").click().run(timeout=180)
    assert not app.exception, [error.message for error in app.exception]
    return app.session_state.get("rag_result") or {}


def test_rag_run_is_written_to_the_database(app, tmp_path):
    result = ask(app)
    assert result.get("context"), "в результате обязан быть блок context с бюджетом"
    db = tmp_path / "tracker.sqlite3"
    assert db.is_file()
    stats = store.stats(path=db)
    assert stats["traces"] == 1
    assert stats["chunks"] >= 1
    assert stats["mean_context_chars"] == result["context"]["used_chars"]
    # Текст вопроса в базе не хранится, даже если он безобидный.
    raw = db.read_bytes()
    assert result["question"].encode()[:20] not in raw


def test_run_records_latency_and_preset(app, tmp_path):
    result = ask(app)
    assert isinstance(result.get("latency_ms"), int) and result["latency_ms"] >= 0
    db = tmp_path / "tracker.sqlite3"
    row = store.recent_traces(limit=1, path=db)[0]
    assert row["preset"] == result["context"]["preset"]
    assert row["latency_ms"] == result["latency_ms"]
    assert row["used_chars"] == result["context"]["used_chars"]


def test_wider_preset_changes_what_is_sent_to_the_model(app, tmp_path):
    """Пресет обязан менять числа, а не только подпись: иначе это не метрика."""
    strict = ask(app)
    app.selectbox(key="rag_preset").set_value("broad").run(timeout=180)
    broad = ask(app)
    assert strict["context"]["budget_chars"] < broad["context"]["budget_chars"]
    assert strict["context"]["refusal_threshold"] > broad["context"]["refusal_threshold"]


def test_feedback_is_attached_to_the_trace_it_was_given_for(app, tmp_path):
    ask(app)
    trace_id = app.session_state.get("rag_trace_id")
    assert trace_id
    app.selectbox(key="feedback_verdict").set_value("не тот источник").run(timeout=180)
    app.text_input(key="feedback_comment").set_value("нужен другой источник").run(timeout=180)
    app.button(key="save_feedback").click().run(timeout=180)
    assert not app.exception, [error.message for error in app.exception]
    db = tmp_path / "tracker.sqlite3"
    assert store.stats(path=db)["feedback"] == 1
    import sqlite3

    with sqlite3.connect(str(db)) as connection:
        row = connection.execute("SELECT trace_id, verdict, comment FROM feedback").fetchone()
    assert row[0] == trace_id and row[1] == "wrong_source" and row[2] == "нужен другой источник"


def test_control_tab_shows_the_database_and_the_skills(app):
    labels = [item.label for item in app.metric]
    assert "Скиллов" in labels
    assert "Доля отказов" in labels
    # Скиллы и harness видны на экране, а не только в командной строке.
    text = " ".join([item.value for item in app.caption] + [item.value for item in app.markdown])
    assert "Скиллы: что умеет система" in text
    assert "harness" in text.lower()
