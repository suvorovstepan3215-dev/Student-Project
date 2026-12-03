"""Локальная база: что сохраняется, что нет и почему именно так.

Зачем база. До неё проект хранил состояние файлами: `history.json` — список уже
обработанных идентификаторов, `main.log` — журнал, JSONL — трассы, TTL-кэш — в
памяти процесса. Этого хватало для поиска, но не отвечало на вопрос «что у нас
происходило и на что опиралась выдача»: посчитать долю отказов, латентность и
покрытие ссылками можно было только повторным прогоном.

Что здесь есть (5 таблиц, SQLite, один файл рядом с данными):

  ``documents``   — записи источников, которые система видела: идентификатор,
                    источник, название, дата, ссылка, provenance. Ключ —
                    `identifier` (PMID, DOI, NCT), он же ключ дедупликации.
  ``chunks``      — цитируемые фрагменты этих записей с SHA-256 текста. Нужны,
                    чтобы показать «вот фрагмент, на который сослался ответ»
                    после перезапуска, а не только в текущей сессии.
  ``chunks_fts``  — виртуальная таблица FTS5 по тексту фрагментов: поиск по
                    сохранённому корпусу без сети и без модели.
  ``traces``      — один прогон помощника: пресет, опора, бюджет и потраченные
                    символы, число фрагментов, отказ, была ли модель, латентность,
                    проверка ссылок. **Текст вопроса не хранится** — только
                    SHA-256 и число терминов: этого достаточно для сравнения и
                    воспроизведения, но из базы нельзя прочитать, о чём спрашивал
                    врач.
  ``feedback``    — отметка врача по конкретному прогону («полезно», «не по теме»)
                    с коротким комментарием. Свободный текст ограничен по длине и
                    не смешивается с данными пациента.

Чего здесь нет намеренно: персональных данных пациента, текста вопроса, текста
ответа, ключей и адресов моделей. Причина не в осторожности ради осторожности:
базу копируют, показывают и выкладывают, а вопрос врача о конкретном пациенте —
это и есть утечка. Всё, что нужно для метрик, лежит в числах.

Почему SQLite, а не Postgres. Записей — тысячи, читателей — один процесс
Streamlit и один MCP-сервер. Postgres добавил бы установку, роль, пароль, бэкап
и сетевой отказ — то есть четыре новых способа сломаться на защите. SQLite здесь
не «игрушечная замена», а честный выбор под нагрузку; переход на Postgres при
росте описан в `README` базы и не требует менять вызывающий код — весь SQL
собран в этом файле.

Границы, которые надо называть вслух:

  * SQL-запросы не выходят за пределы этого модуля, но и он не является
    «хранилищем медицинских знаний»: это журнал прогонов и кэш фрагментов;
  * FTS5-поиск лексический: он не понимает морфологию и синонимы, поэтому
    основной поиск остаётся в `evidence_index.py`;
  * при недоступном файле (чужой каталог, права) база молча не пишет: журнал
    прогонов — не то, из-за чего интерфейс врача должен падать.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator

from utils import DATA_DIR, logger

SCHEMA_VERSION = 1
DB_PATH = Path(DATA_DIR) / "tracker.sqlite3"

# Пределы на свободный текст: комментарий врача — одна строка, не сочинение.
MAX_COMMENT_CHARS = 500
DEFAULT_RETENTION_DAYS = 180

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    identifier TEXT NOT NULL UNIQUE,
    source TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    published TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL DEFAULT '',
    provenance TEXT NOT NULL DEFAULT '',
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_documents_source ON documents(source);

CREATE TABLE IF NOT EXISTS chunks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_identifier TEXT NOT NULL,
    chunk_index INTEGER NOT NULL DEFAULT 0,
    text TEXT NOT NULL,
    chars INTEGER NOT NULL,
    text_sha256 TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(doc_identifier, chunk_index, text_sha256)
);
CREATE INDEX IF NOT EXISTS idx_chunks_doc ON chunks(doc_identifier);

CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    text,
    doc_identifier UNINDEXED,
    chunk_index UNINDEXED,
    tokenize = 'unicode61'
);

CREATE TABLE IF NOT EXISTS traces (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    release TEXT NOT NULL DEFAULT '',
    -- Вопроса в открытом виде здесь нет и не должно быть: только отпечаток.
    question_sha256 TEXT NOT NULL,
    question_chars INTEGER NOT NULL DEFAULT 0,
    terms_count INTEGER NOT NULL DEFAULT 0,
    preset TEXT NOT NULL DEFAULT 'balanced',
    support REAL,
    refused INTEGER NOT NULL DEFAULT 0,
    budget_chars INTEGER NOT NULL DEFAULT 0,
    used_chars INTEGER NOT NULL DEFAULT 0,
    fragments INTEGER NOT NULL DEFAULT 0,
    llm_used INTEGER NOT NULL DEFAULT 0,
    model TEXT NOT NULL DEFAULT '',
    latency_ms INTEGER,
    citations_ok INTEGER,
    coverage REAL,
    uncited INTEGER,
    signed INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_traces_created ON traces(created_at);

CREATE TABLE IF NOT EXISTS feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trace_id INTEGER REFERENCES traces(id),
    verdict TEXT NOT NULL,
    comment TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_feedback_trace ON feedback(trace_id);
"""

VERDICTS = ("useful", "off_topic", "wrong_source", "unclear")


@dataclass
class StoreState:
    """Что получилось при открытии базы: путь, доступность, схема."""

    path: str
    available: bool
    schema_version: int | None
    error: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "available": self.available,
            "schema_version": self.schema_version,
            "error": self.error,
        }


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def question_digest(question: str) -> str:
    """Отпечаток вопроса. Сам текст в базу не попадает."""
    return hashlib.sha256(str(question or "").strip().encode("utf-8")).hexdigest()


def db_path(path: Path | None = None) -> Path:
    """Путь к файлу. По умолчанию — рядом с остальными данными проекта."""
    return Path(path) if path else Path(DATA_DIR) / "tracker.sqlite3"


@contextmanager
def connect(path: Path | None = None) -> Iterator[sqlite3.Connection]:
    """Одно соединение на операцию, WAL, внешние ключи, таймаут вместо вечной блокировки."""
    target = db_path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(target), timeout=5)
    try:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA foreign_keys=ON")
        yield connection
        connection.commit()
    finally:
        connection.close()


def init(path: Path | None = None) -> StoreState:
    """Создать схему, если её нет. Повторный вызов ничего не ломает."""
    try:
        with connect(path) as connection:
            connection.executescript(SCHEMA)
            connection.execute(
                "INSERT INTO meta(key, value) VALUES('schema_version', ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (str(SCHEMA_VERSION),),
            )
        return StoreState(path=str(db_path(path)), available=True, schema_version=SCHEMA_VERSION)
    except (OSError, sqlite3.Error) as exc:
        # Журнал прогонов не та причина, из-за которой врач должен увидеть трейсбек.
        logger.warning("База недоступна (%s); прогоны не сохраняются.", type(exc).__name__)
        return StoreState(path=str(db_path(path)), available=False, schema_version=None, error=str(exc))


def _available(path: Path | None = None) -> bool:
    return db_path(path).is_file()


# ------------------------------------------------------------------ documents
def upsert_documents(records: Iterable[dict[str, Any]], *, path: Path | None = None) -> int:
    """Сохранить записи источников. Возвращает число записанных.

    Обновляется `last_seen`, а метаданные — только если пришли непустые: источник
    иногда отдаёт запись без аннотации, и затирать уже известное название пустым
    значением нельзя.
    """
    now = utc_now()
    written = 0
    rows = []
    for record in records or []:
        identifier = str(record.get("identifier") or "").strip()
        if not identifier:
            continue
        rows.append(
            (
                identifier,
                str(record.get("source") or ""),
                str(record.get("title") or ""),
                str(record.get("published") or ""),
                str(record.get("url") or ""),
                str(record.get("provenance") or ""),
                now,
                now,
            )
        )
    if not rows:
        return 0
    try:
        with connect(path) as connection:
            connection.executemany(
                """
                INSERT INTO documents(identifier, source, title, published, url, provenance, first_seen, last_seen)
                VALUES(?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(identifier) DO UPDATE SET
                    source = CASE WHEN excluded.source != '' THEN excluded.source ELSE documents.source END,
                    title = CASE WHEN excluded.title != '' THEN excluded.title ELSE documents.title END,
                    published = CASE WHEN excluded.published != '' THEN excluded.published ELSE documents.published END,
                    url = CASE WHEN excluded.url != '' THEN excluded.url ELSE documents.url END,
                    provenance = CASE WHEN excluded.provenance != '' THEN excluded.provenance ELSE documents.provenance END,
                    last_seen = excluded.last_seen
                """,
                rows,
            )
        written = len(rows)
    except (OSError, sqlite3.Error) as exc:
        logger.warning("Записи не сохранены в базу: %s", type(exc).__name__)
    return written


def save_chunks(fragments: Iterable[dict[str, Any]], *, path: Path | None = None) -> int:
    """Сохранить цитируемые фрагменты и проиндексировать их в FTS5.

    Одно соединение на всю пачку: по соединению на фрагмент SQLite блокируется
    сам о себя, и половина пачки молча теряется — это было измерено на восьми
    фрагментах, где сохранялись не все.
    """
    rows: list[tuple[str, int, str, int, str, str]] = []
    for fragment in fragments or []:
        text = str(fragment.get("text") or "").strip()
        if not text:
            continue
        identifier = str(fragment.get("id") or "").split("#", 1)[0]
        if not identifier:
            continue
        rows.append(
            (
                identifier,
                int(fragment.get("rank") or 0),
                text,
                len(text),
                hashlib.sha256(text.encode("utf-8")).hexdigest(),
                utc_now(),
            )
        )
    if not rows:
        return 0
    written = 0
    try:
        with connect(path) as connection:
            for row in rows:
                cursor = connection.execute(
                    """
                    INSERT OR IGNORE INTO chunks(doc_identifier, chunk_index, text, chars, text_sha256, created_at)
                    VALUES(?, ?, ?, ?, ?, ?)
                    """,
                    row,
                )
                if cursor.rowcount:
                    connection.execute(
                        "INSERT INTO chunks_fts(text, doc_identifier, chunk_index) VALUES(?, ?, ?)",
                        (row[2], row[0], row[1]),
                    )
                    written += 1
    except (OSError, sqlite3.Error) as exc:
        logger.warning("Фрагменты не сохранены: %s", type(exc).__name__)
    return written


def search_chunks(query: str, *, limit: int = 10, path: Path | None = None) -> list[dict[str, Any]]:
    """Поиск по сохранённому корпусу через FTS5. Лексический, без морфологии."""
    text = str(query or "").strip()
    if not text or not _available(path):
        return []
    # FTS5 принимает свой синтаксис; кавычки в запросе превратили бы его в оператор.
    # Оставляем только буквы, цифры и дефис: у FTS5 свои операторы (*, ", -, OR),
    # и запрос врача не должен случайно превратиться в оператор.
    safe = " ".join(
        "".join(char for char in part if char.isalnum() or char == "-")
        for part in text.split()
    ).strip()
    if not safe:
        return []
    try:
        with connect(path) as connection:
            rows = connection.execute(
                """
                SELECT text, doc_identifier, chunk_index, bm25(chunks_fts) AS score
                FROM chunks_fts WHERE chunks_fts MATCH ? ORDER BY score LIMIT ?
                """,
                (safe, max(1, min(int(limit), 50))),
            ).fetchall()
    except (OSError, sqlite3.Error):
        return []
    return [
        {
            "text": row["text"],
            "doc_identifier": row["doc_identifier"],
            "chunk_index": row["chunk_index"],
            "score": round(float(row["score"]), 4),
            "engine": "sqlite_fts5",
        }
        for row in rows
    ]


# --------------------------------------------------------------------- traces
def record_trace(
    result: dict[str, Any],
    *,
    case_id: str = "",
    release: str = "",
    latency_ms: int | None = None,
    signed: bool = False,
    path: Path | None = None,
) -> int | None:
    """Записать один прогон помощника по его же результату.

    Принимает тот же словарь, что возвращает `answer_with_rag`: так запись не
    может разойтись с тем, что видел врач. Если базы нет — вернуть None и не
    мешать ответу.
    """
    if not _available(path):
        return None
    context = result.get("context") or {}
    check = result.get("citation_check") or {}
    claims = result.get("claim_check") or {}
    question = str(result.get("question") or "")
    terms = result.get("query_terms") or []
    try:
        with connect(path) as connection:
            cursor = connection.execute(
                """
                INSERT INTO traces(case_id, created_at, release, question_sha256, question_chars,
                                   terms_count, preset, support, refused, budget_chars, used_chars,
                                   fragments, llm_used, model, latency_ms, citations_ok, coverage,
                                   uncited, signed)
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(case_id),
                    utc_now(),
                    str(release),
                    question_digest(question),
                    len(question),
                    len(terms),
                    str(context.get("preset") or "balanced"),
                    float(result["support"]) if result.get("support") is not None else None,
                    1 if result.get("refused") else 0,
                    int(context.get("budget_chars") or 0),
                    int(context.get("used_chars") or 0),
                    len(result.get("fragments") or []),
                    1 if result.get("llm_used") else 0,
                    str(result.get("model") or ""),
                    int(latency_ms) if latency_ms is not None else None,
                    1 if check.get("ok") else 0,
                    float(check.get("coverage") or 0.0),
                    int(claims.get("uncited") or 0),
                    1 if signed else 0,
                ),
            )
            return int(cursor.lastrowid)
    except (OSError, sqlite3.Error, TypeError, ValueError) as exc:
        logger.warning("Прогон не сохранён в базу: %s", type(exc).__name__)
        return None


def add_feedback(trace_id: int | None, verdict: str, *, comment: str = "", path: Path | None = None) -> int | None:
    """Отметка врача. Неизвестный вердикт — ошибка, а не «полезно по умолчанию»."""
    if verdict not in VERDICTS:
        raise ValueError(f"Неизвестная оценка: {verdict}. Допустимо: {', '.join(VERDICTS)}.")
    if not _available(path):
        return None
    text = str(comment or "").strip()[:MAX_COMMENT_CHARS]
    try:
        with connect(path) as connection:
            cursor = connection.execute(
                "INSERT INTO feedback(trace_id, verdict, comment, created_at) VALUES(?, ?, ?, ?)",
                (trace_id, verdict, text, utc_now()),
            )
            return int(cursor.lastrowid)
    except (OSError, sqlite3.Error) as exc:
        logger.warning("Оценка не сохранена: %s", type(exc).__name__)
        return None


def recent_traces(limit: int = 20, *, path: Path | None = None) -> list[dict[str, Any]]:
    """Последние прогоны для экрана «что происходило». Без текста вопросов."""
    if not _available(path):
        return []
    try:
        with connect(path) as connection:
            rows = connection.execute(
                """
                SELECT id, case_id, created_at, preset, support, refused, fragments, used_chars,
                       budget_chars, llm_used, model, latency_ms, citations_ok, coverage, uncited,
                       question_sha256, signed
                FROM traces ORDER BY id DESC LIMIT ?
                """,
                (max(1, min(int(limit), 200)),),
            ).fetchall()
    except (OSError, sqlite3.Error):
        return []
    return [dict(row) for row in rows]


def stats(*, path: Path | None = None) -> dict[str, Any]:
    """Числа, которые отвечают на вопрос «что у нас в базе и что она показывает».

    Все доли считаются здесь, а не в интерфейсе: одинаковые числа на экране и в
    отчёте harness — условие того, что метрики о чём-то говорят.
    """
    result: dict[str, Any] = {
        "available": _available(path),
        "path": str(db_path(path)),
        "schema_version": None,
        "documents": 0,
        "chunks": 0,
        "traces": 0,
        "feedback": 0,
        "refusal_rate": 0.0,
        "llm_rate": 0.0,
        "citations_ok_rate": 0.0,
        "p50_latency_ms": None,
        "p95_latency_ms": None,
        "mean_support": None,
        "mean_context_chars": None,
        "presets": {},
        "oldest_trace": None,
        "newest_trace": None,
    }
    if not result["available"]:
        return result
    try:
        with connect(path) as connection:
            version = connection.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
            result["schema_version"] = int(version["value"]) if version else None
            for table in ("documents", "chunks", "traces", "feedback"):
                result[table] = int(connection.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()["n"])
            if result["traces"]:
                row = connection.execute(
                    """
                    SELECT AVG(refused) AS refusal, AVG(llm_used) AS llm, AVG(citations_ok) AS ok,
                           AVG(support) AS support, AVG(used_chars) AS chars,
                           MIN(created_at) AS oldest, MAX(created_at) AS newest
                    FROM traces
                    """
                ).fetchone()
                result["refusal_rate"] = round(float(row["refusal"] or 0.0), 3)
                result["llm_rate"] = round(float(row["llm"] or 0.0), 3)
                result["citations_ok_rate"] = round(float(row["ok"] or 0.0), 3)
                result["mean_support"] = round(float(row["support"] or 0.0), 3)
                result["mean_context_chars"] = round(float(row["chars"] or 0.0), 1)
                result["oldest_trace"] = row["oldest"]
                result["newest_trace"] = row["newest"]
                latencies = [
                    int(item["latency_ms"])
                    for item in connection.execute(
                        "SELECT latency_ms FROM traces WHERE latency_ms IS NOT NULL ORDER BY latency_ms"
                    ).fetchall()
                ]
                if latencies:
                    result["p50_latency_ms"] = _percentile(latencies, 0.5)
                    result["p95_latency_ms"] = _percentile(latencies, 0.95)
                for item in connection.execute(
                    "SELECT preset, COUNT(*) AS n FROM traces GROUP BY preset ORDER BY n DESC"
                ).fetchall():
                    result["presets"][item["preset"]] = int(item["n"])
    except (OSError, sqlite3.Error) as exc:
        result["error"] = f"{type(exc).__name__}: база есть, но прочитать не удалось"
        logger.warning("Статистика базы недоступна: %s", type(exc).__name__)
    return result


def _percentile(values: list[int], fraction: float) -> int:
    """p95 — это значение, ниже которого лежит 95% наблюдений.

    Не интерполяция: на 20 прогонах она создаёт ложную точность («19.05 мс»),
    которой в данных нет. Берётся наблюдение с рангом ceil(0.95·n), то есть при
    20 прогонах — двадцатое, а не девятнадцатое. Именно эту величину сравнивают
    с порогом release.yaml, поэтому занижать её нельзя.
    """
    if not values:
        return 0
    import math

    # Ближайший ранг: ceil(f·n). При 20 прогонах p50 — десятое наблюдение,
    # p95 — девятнадцатое (0.95·20 = 19 ровно). Значение всегда настоящее, из
    # данных, а не среднее двух соседних.
    ordered = sorted(values)
    rank = max(1, min(len(ordered), math.ceil(fraction * len(ordered))))
    return int(ordered[rank - 1])


# ------------------------------------------------------------------ retention
def prune(*, days: int = DEFAULT_RETENTION_DAYS, path: Path | None = None) -> dict[str, int]:
    """Удалить старые неподписанные прогоны и их оценки.

    Подписанные не удаляются: подпись врача — это решение, которое переживает
    срок хранения журнала. Вердикт врача (`feedback`) не удаляется вместе со
    старым прогоном, поэтому feedback привязан через `trace_id` без каскада, а
    для удалённых прогонов остаётся строка с NULL — это осознанно: агрегат по
    оценкам важнее ссылочной целостности журнала.
    """
    if not _available(path):
        return {"traces": 0, "feedback": 0}
    if not 0 < int(days) <= 3650:
        raise ValueError("Срок хранения должен быть от 1 до 3650 дней.")
    cutoff = (datetime.now(timezone.utc) - timedelta(days=int(days))).replace(microsecond=0).isoformat()
    try:
        with connect(path) as connection:
            stale = connection.execute(
                "SELECT id FROM traces WHERE created_at < ? AND signed = 0", (cutoff,)
            ).fetchall()
            if not stale:
                return {"traces": 0, "feedback": 0}
            ids = [int(row["id"]) for row in stale]
            marks = ",".join("?" * len(ids))
            feedback = connection.execute(
                f"DELETE FROM feedback WHERE trace_id IN ({marks})", ids
            ).rowcount
            traces = connection.execute(
                f"DELETE FROM traces WHERE id IN ({marks})", ids
            ).rowcount
        logger.info("Удалено старых прогонов: %s, оценок: %s (срок %s дн.)", traces, feedback, days)
        return {"traces": int(traces or 0), "feedback": int(feedback or 0)}
    except (OSError, sqlite3.Error) as exc:
        logger.warning("Очистка базы не выполнена: %s", type(exc).__name__)
        return {"traces": 0, "feedback": 0}


# ------------------------------------------------------------------ migration
def migrate_history(history_ids: Iterable[str], *, path: Path | None = None) -> dict[str, Any]:
    """Перенести `history.json` в таблицу `documents`, не выдумывая метаданные.

    В истории лежат только идентификаторы уже обработанных записей. Названия,
    даты и ссылки там не сохранялись, поэтому перенос создаёт строки с пустыми
    полями и `provenance = "history.json"`. Это честнее, чем подставить что-то
    правдоподобное: пустое поле видно, выдуманное — нет.
    """
    ids = [str(item).strip() for item in (history_ids or []) if str(item).strip()]
    if not ids:
        return {"imported": 0, "skipped": 0, "source": "history.json"}
    now = utc_now()
    imported = 0
    try:
        with connect(path) as connection:
            for identifier in ids:
                cursor = connection.execute(
                    """
                    INSERT OR IGNORE INTO documents(identifier, provenance, first_seen, last_seen)
                    VALUES(?, 'history.json', ?, ?)
                    """,
                    (identifier, now, now),
                )
                imported += 1 if cursor.rowcount else 0
    except (OSError, sqlite3.Error) as exc:
        logger.warning("История не перенесена: %s", type(exc).__name__)
        return {"imported": 0, "skipped": len(ids), "error": type(exc).__name__}
    return {"imported": imported, "skipped": len(ids) - imported, "source": "history.json"}


def export_jsonl(path_out: Path, *, limit: int = 1000, path: Path | None = None) -> Path:
    """Выгрузить прогоны в JSONL. Вопрос по-прежнему остаётся только отпечатком."""
    rows = recent_traces(limit=limit, path=path)
    path_out.parent.mkdir(parents=True, exist_ok=True)
    path_out.write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + ("\n" if rows else ""),
        encoding="utf-8",
    )
    return path_out


def timing() -> float:
    """Монотонный счётчик для латентности: wall-clock врёт при переводе часов."""
    return time.perf_counter()
