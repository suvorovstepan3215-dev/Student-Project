"""Командная строка планировщика: справка не должна запускать работу.

Найдено при перепроверке проекта: `python Лекция_3/main.py --help` не отвечал.
Файл не разбирал аргументы вовсе, поэтому `--help` попадал в `main()`, тот
поднимал планировщик, и первый же цикл уходил в девять источников по сети.
Команда «покажи справку» висела минутами и ходила наружу — то есть интерфейс
вёл себя хуже, чем отсутствие интерфейса.

Тесты держат три свойства, каждое из которых было нарушено:

1. `--help` печатает справку и выходит, **не** обращаясь к сети;
2. `--check` описывает настройку тоже без сети — это способ понять, что
   запустится, до запуска;
3. код возврата у `--run-now` отражает исход, а не факт старта: в cron нужно
   различать «цикл прошёл» и «цикл прошёл с ошибками источников».
"""

import sys
from datetime import date
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
if str(HERE.parent) not in sys.path:
    sys.path.insert(0, str(HERE.parent))

import main as pipeline  # noqa: E402


class _Results:
    def __init__(self, errors):
        self.errors = errors


@pytest.fixture
def no_network(monkeypatch):
    """Любая попытка пойти в источник — падение теста, а не тихий выход в сеть."""

    def forbidden(*args, **kwargs):
        raise AssertionError("справка и --check не должны ходить в сеть")

    for name in ("get_new_items", "fetch_source", "send_email"):
        if hasattr(pipeline, name):
            monkeypatch.setattr(pipeline, name, forbidden)


def test_help_prints_usage_and_does_not_start_the_scheduler(monkeypatch, no_network, capsys):
    """`--help` — справка и выход, без планировщика и без сети."""

    def scheduler_must_not_start(*args, **kwargs):
        raise AssertionError("планировщик не должен подниматься на --help")

    monkeypatch.setattr(pipeline, "create_scheduler", scheduler_must_not_start)
    with pytest.raises(SystemExit) as exit_info:
        pipeline.main(["--help"])
    assert exit_info.value.code == 0
    printed = capsys.readouterr().out
    assert "usage:" in printed
    assert "--run-now" in printed
    assert "--check" in printed


def test_check_describes_the_configuration_without_network(monkeypatch, no_network, capsys):
    """`--check` называет интервал, темы, источники и состояние email."""
    monkeypatch.setattr(
        pipeline,
        "load_config",
        lambda: {
            "check_interval_seconds": 900,
            "topics": ["диабет", "гипертензия"],
            "sources": ["pubmed", "crossref"],
            "rows_per_source": 10,
            "email": {"enabled": False},
            "history_size": 50,
        },
    )
    assert pipeline.main(["--check"]) == 0
    printed = capsys.readouterr().out
    assert "interval_seconds: 900" in printed
    assert "topics: 2" in printed
    assert "sources: 2" in printed
    assert "rows: 10" in printed
    assert "email_enabled: False" in printed
    assert "history_size: 50" in printed


def test_check_reports_that_the_email_key_is_not_taken_from_config():
    """В описании сказано, откуда берётся ключ: не из config.yaml.

    Это не мелочь: ключ в конфиге — способ показать его всем, у кого есть доступ
    к файлу.
    """
    summary = pipeline.describe_run({"topics": [], "sources": [], "email": {}})
    assert "окружения" in summary["note"]


def test_run_now_returns_zero_when_sources_answered(monkeypatch):
    """Цикл без ошибок источников — код 0."""
    monkeypatch.setattr(pipeline, "process_items", lambda **kwargs: _Results([]))
    assert pipeline.main(["--run-now"]) == 0


def test_run_now_returns_non_zero_when_sources_failed(monkeypatch):
    """Цикл с ошибками источников — ненулевой код.

    Иначе cron не отличит «всё прошло» от «все источники недоступны», и поломка
    сбора останется незамеченной.
    """
    monkeypatch.setattr(pipeline, "process_items", lambda **kwargs: _Results(["SSL", "timeout"]))
    assert pipeline.main(["--run-now"]) == 1


def test_run_now_does_not_send_email_by_default(monkeypatch):
    """`--run-now` не отправляет письма: отправка — отдельное явное действие.

    Проверка и ручной прогон не должны рассылать уведомления по адресам из
    конфига.
    """
    captured = {}

    def fake_process(**kwargs):
        captured.update(kwargs)
        return _Results([])

    monkeypatch.setattr(pipeline, "process_items", fake_process)
    pipeline.main(["--run-now"])
    assert captured.get("send") is False


def test_run_now_and_check_cannot_be_combined(monkeypatch):
    """Два режима одновременно — ошибка разбора аргументов.

    Иначе запуск был бы неоднозначным, а поведение зависело бы от порядка
    проверок в коде.
    """
    with pytest.raises(SystemExit) as exit_info:
        pipeline.main(["--run-now", "--check"])
    assert exit_info.value.code != 0


def test_unknown_flag_is_refused(monkeypatch):
    """Неизвестный флаг — ошибка, а не тихий запуск планировщика."""
    with pytest.raises(SystemExit) as exit_info:
        pipeline.main(["--нет-такого"])
    assert exit_info.value.code != 0


def test_no_flags_means_scheduler(monkeypatch):
    """Без флагов поднимается планировщик — прежнее поведение сохранено."""
    started = {}

    class Scheduler:
        def start(self):
            started["start"] = True

        def shutdown(self, wait=True):
            started["shutdown"] = True

    monkeypatch.setattr(pipeline, "create_scheduler", lambda: Scheduler())
    monkeypatch.setattr(pipeline.time, "sleep", _stop_after_one_sleep)
    assert pipeline.main([]) == 0
    assert started == {"start": True, "shutdown": True}


def _stop_after_one_sleep(_seconds):
    raise KeyboardInterrupt


def test_describe_run_survives_an_empty_config(tmp_path, monkeypatch):
    """Пустой конфиг не ломает описание: значения по умолчанию названы."""
    monkeypatch.setattr(pipeline, "load_config", lambda: {})
    summary = pipeline.describe_run()
    assert summary["interval_seconds"] == 3600
    assert summary["topics"] == 0
    assert summary["email_enabled"] is False


def test_process_items_is_unaffected_by_the_cli_split():
    """Разбор аргументов не сломал сам цикл: он по-прежнему вызывается напрямую.

    Это важно, потому что `main.py` используют не только из командной строки —
    Streamlit вызывает `process_items` напрямую, и контракт функции не менялся.
    """
    assert callable(pipeline.process_items)
    signature = pipeline.process_items.__code__.co_varnames
    for name in ("topics", "sources", "rows", "send", "date_from", "date_to"):
        assert name in signature, name


def test_a_date_default_is_still_a_date():
    """Даты по умолчанию в цикле — настоящие даты, а не строки."""
    from utils import resolve_date_range

    start, end = resolve_date_range("week", today=date(2026, 1, 10))
    assert isinstance(start, date) and isinstance(end, date)
