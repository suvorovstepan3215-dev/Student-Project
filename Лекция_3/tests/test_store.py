"""База: что сохраняется, что не сохраняется и как она отказывает.

Главная проверка здесь — не «таблицы создались», а приватность и деградация:
текста вопроса в файле нет, персональных полей нет, а недоступная база не
превращается в исключение для интерфейса.
"""

import sqlite3
import sys
from pathlib import Path

import pytest

PROJECT = Path(__file__).resolve().parents[1]
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

import store  # noqa: E402

SECRET_QUESTION = "Пациент Иванов И.И., 62 года, вопрос про метформин"


@pytest.fixture()
def db(tmp_path):
    path = tmp_path / "store.sqlite3"
    state = store.init(path=path)
    assert state.available and state.schema_version == store.SCHEMA_VERSION
    return path


def rag_result(**overrides):
    base = {
        "question": SECRET_QUESTION,
        "support": 0.5,
        "refused": False,
        "llm_used": True,
        "model": "qwen2.5:7b",
        "query_terms": ["metformin", "метформин"],
        "context": {
            "preset": "balanced",
            "budget_chars": 6000,
            "used_chars": 1200,
            "fragments": 3,
        },
        "fragments": [{"id": "pmid:1#1", "rank": 1, "text": "Metformin lowered HbA1c."}],
        "citation_check": {"ok": True, "coverage": 0.9},
        "claim_check": {"uncited": 1},
    }
    base.update(overrides)
    return base


# ------------------------------------------------------------------ схема
def test_schema_has_the_four_tables_and_the_search_index(db):
    with sqlite3.connect(str(db)) as connection:
        names = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"documents", "chunks", "traces", "feedback", "chunks_fts", "meta"} <= names


def test_init_is_idempotent(db):
    assert store.init(path=db).available
    assert store.stats(path=db)["schema_version"] == store.SCHEMA_VERSION


# -------------------------------------------------------------- приватность
def test_question_text_is_not_written_to_the_file(db):
    store.record_trace(rag_result(), path=db)
    raw = db.read_bytes()
    assert "Иванов".encode() not in raw
    assert "метформин".encode() not in raw
    # Отпечаток при этом есть — иначе прогоны нельзя сравнить.
    row = store.recent_traces(limit=1, path=db)[0]
    assert row["question_sha256"] == store.question_digest(SECRET_QUESTION)
    assert row["question_sha256"] != store.question_digest("другой вопрос")


def test_answer_text_and_patient_fields_have_nowhere_to_go(db):
    """В таблицах нет колонок под текст ответа, имя и дату рождения пациента."""
    with sqlite3.connect(str(db)) as connection:
        columns = set()
        for table in ("documents", "chunks", "traces", "feedback"):
            columns |= {row[1].lower() for row in connection.execute(f"PRAGMA table_info({table})")}
    for forbidden in ("answer", "question", "patient", "name", "birth", "fio", "comment_text"):
        assert forbidden not in columns


def test_feedback_comment_is_bounded(db):
    trace_id = store.record_trace(rag_result(), path=db)
    store.add_feedback(trace_id, "useful", comment="я" * 2000, path=db)
    with sqlite3.connect(str(db)) as connection:
        length = connection.execute("SELECT length(comment) FROM feedback").fetchone()[0]
    assert length == store.MAX_COMMENT_CHARS


def test_unknown_feedback_verdict_is_an_error(db):
    with pytest.raises(ValueError):
        store.add_feedback(None, "awesome", path=db)


# ------------------------------------------------------------------ записи
def test_documents_are_deduplicated_and_keep_richer_metadata(db):
    store.upsert_documents(
        [{"identifier": "pmid:1", "source": "pubmed", "title": "Metformin", "url": "https://e/1"}],
        path=db,
    )
    # Второй раз источник пришёл без названия: затирать известное нельзя.
    store.upsert_documents([{"identifier": "pmid:1", "source": "pubmed"}], path=db)
    values = store.stats(path=db)
    assert values["documents"] == 1
    with sqlite3.connect(str(db)) as connection:
        title = connection.execute("SELECT title FROM documents WHERE identifier='pmid:1'").fetchone()[0]
    assert title == "Metformin"


def test_records_without_identifier_are_skipped(db):
    assert store.upsert_documents([{"title": "без идентификатора"}, {"identifier": " "}], path=db) == 0


def test_chunks_are_deduplicated_and_searchable(db):
    fragment = [{"id": "pmid:1#1", "rank": 1, "text": "Metformin lowered HbA1c in type 2 diabetes."}]
    assert store.save_chunks(fragment, path=db) == 1
    assert store.save_chunks(fragment, path=db) == 0
    hits = store.search_chunks("metformin", path=db)
    assert hits and hits[0]["doc_identifier"] == "pmid:1"


def test_fts_query_cannot_inject_operators(db):
    store.save_chunks([{"id": "pmid:1#1", "rank": 1, "text": "Metformin lowered HbA1c."}], path=db)
    # Если оператор дойдёт до FTS5, запрос либо упадёт, либо совпадёт не с тем.
    assert store.search_chunks('met* OR "form"', path=db) == []
    assert store.search_chunks("", path=db) == []


# ------------------------------------------------------------------ метрики
def test_stats_compute_rates_from_the_traces(db):
    store.record_trace(rag_result(), latency_ms=100, path=db)
    store.record_trace(rag_result(refused=True, llm_used=False), latency_ms=400, path=db)
    stats = store.stats(path=db)
    assert stats["traces"] == 2
    assert stats["refusal_rate"] == 0.5
    assert stats["llm_rate"] == 0.5
    assert stats["p50_latency_ms"] in {100, 400}
    assert stats["presets"] == {"balanced": 2}


def test_percentile_is_a_real_observation_not_an_interpolation():
    """Значение всегда из данных: интерполяция дала бы 19.05 мс, которых не было."""
    values = list(range(1, 21))
    assert store._percentile(values, 0.5) == 10
    assert store._percentile(values, 0.95) == 19
    assert all(store._percentile(values, fraction) in values for fraction in (0.5, 0.9, 0.95, 1.0))
    assert store._percentile([5], 0.95) == 5
    assert store._percentile([], 0.95) == 0


def test_export_jsonl_contains_no_question_text(db, tmp_path):
    store.record_trace(rag_result(), path=db)
    out = store.export_jsonl(tmp_path / "traces.jsonl", path=db)
    text = out.read_text(encoding="utf-8")
    assert "Иванов" not in text and "question_sha256" in text


# --------------------------------------------------------------- деградация
def test_missing_database_is_reported_not_raised(tmp_path):
    missing = tmp_path / "absent.sqlite3"
    assert store.stats(path=missing)["available"] is False
    assert store.record_trace(rag_result(), path=missing) is None
    assert store.add_feedback(None, "useful", path=missing) is None
    assert store.search_chunks("metformin", path=missing) == []
    assert store.recent_traces(path=missing) == []
    assert store.prune(path=missing) == {"traces": 0, "feedback": 0}


def test_prune_keeps_signed_traces(db):
    signed = store.record_trace(rag_result(), path=db, signed=True)
    unsigned = store.record_trace(rag_result(), path=db)
    # Отодвигаем обе записи в прошлое, не дожидаясь реального времени.
    with sqlite3.connect(str(db)) as connection:
        connection.execute("UPDATE traces SET created_at='2000-01-01T00:00:00+00:00'")
    store.prune(days=1, path=db)
    remaining = {row["id"] for row in store.recent_traces(path=db)}
    assert remaining == {signed} and unsigned not in remaining


def test_prune_rejects_impossible_retention(db):
    with pytest.raises(ValueError):
        store.prune(days=0, path=db)


# ----------------------------------------------------------------- миграция
def test_history_migration_does_not_invent_metadata(db):
    report = store.migrate_history(["pmid:1", "pmid:2", "pmid:1"], path=db)
    assert report["imported"] == 2 and report["skipped"] == 1
    with sqlite3.connect(str(db)) as connection:
        rows = connection.execute("SELECT identifier, title, url, provenance FROM documents").fetchall()
    assert {row[0] for row in rows} == {"pmid:1", "pmid:2"}
    assert all(row[1] == "" and row[2] == "" and row[3] == "history.json" for row in rows)


def test_keeping_history_is_safe_on_a_read_only_target(tmp_path):
    """Недоступный файл — предупреждение в журнал, а не падение."""
    blocked = tmp_path / "missing" / "db.sqlite3"
    report = store.migrate_history(["pmid:1"], path=blocked)
    assert report["imported"] >= 0
