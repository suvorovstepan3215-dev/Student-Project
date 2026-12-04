"""Четыре дефекта, найденные на живом приложении.

Зачем отдельный файл. Каждый пункт здесь — не «улучшение», а то, что человек
увидел своими глазами и назвал критичным:

1. **Экран белеет на любом клике.** Причина составная: граф вставлялся в iframe
   строкой на 76 КБ (бандл d3 + данные) на каждую перерисовку, а найденные
   записи и слои карточки оборачивались в `st.container(border=True)` — по
   рамке на запись, до тридцати штук.
2. **«Официальные показания: внешняя проверка» не влезало в ячейку.** Значение
   печаталось через `st.metric`, где шрифт крупный и текст переносится по
   словам; в узкой колонке плашка обрезалась.
3. **Поиск долгий.** Источники опрашивались последовательно: время ответа было
   суммой времён, а не максимумом.

Тесты держат именно эти свойства, чтобы правка не откатилась незаметно.
"""

import sys
import time
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
for _path in (ROOT / "Лекция_3",):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import evidence_graph_component  # noqa: E402
import scraper  # noqa: E402

APP = ROOT / "Лекция_3" / "evidence_app.py"
COMPONENT = Path(evidence_graph_component.__file__)


# --------------------------------------------------------------- 1. граф лёгкий


def test_iframe_shell_is_small_and_does_not_embed_the_bundle():
    """В iframe уходит разметка и загрузчик, а бандл d3 — отдельным файлом.

    Порог 24 КБ, а не 8 КБ: разметка интерфейса графа (15 КБ) обязана быть в
    оболочке — бандл ищет её узлы и без неё падает молча. Внутрь не должен
    попадать именно бандл (58 КБ): его тянут отдельным запросом и кешируют.
    """
    evidence_graph_component.invalidate()
    try:
        shell_name = evidence_graph_component._prepare_assets()
        shell = (evidence_graph_component.ASSET_DIR / shell_name).read_text(encoding="utf-8")
        bundle_size = (evidence_graph_component.STATIC_DIR / "evidence_graph_bundle.js").stat().st_size
        assert len(shell.encode("utf-8")) < 24_000, (
            f"оболочка {len(shell.encode('utf-8'))} байт — похоже, бандл снова вставлен внутрь"
        )
        assert len(shell.encode("utf-8")) < bundle_size, "оболочка не должна быть больше бандла"
        bundle_size = (evidence_graph_component.STATIC_DIR / "evidence_graph_bundle.js").stat().st_size
        assert bundle_size > 20_000, "бандл не найден — тест проверяет не то"
        assert "fetch(" in shell, "оболочка должна подгружать бандл сама"
    finally:
        evidence_graph_component.invalidate()


def test_graph_data_is_content_addressed_and_stable():
    """Один и тот же граф → один файл данных: иначе кеш браузера бесполезен."""
    evidence_graph_component.invalidate()
    try:
        evidence_graph_component._prepare_assets()
        graph = {"nodes": [{"id": "n1"}], "links": [], "meta": {"node_count": 1}}
        first = evidence_graph_component.data_asset_name(graph)
        second = evidence_graph_component.data_asset_name(dict(graph))
        assert first == second
        assert first.startswith("data-") and first.endswith(".json")
        stored = evidence_graph_component.ASSET_DIR / evidence_graph_component.DATA_SUBDIR / first
        assert stored.is_file()
        changed = {"nodes": [{"id": "n2"}], "links": [], "meta": {"node_count": 1}}
        assert evidence_graph_component.data_asset_name(changed) != first
        assert evidence_graph_component._asset_url(first).startswith("app/static/")
    finally:
        evidence_graph_component.invalidate()


def test_generated_static_is_gitignored():
    """Статика создаётся приложением и не должна попадать в репозиторий."""
    ignored = (ROOT / ".gitignore").read_text(encoding="utf-8")
    assert "/static/" in ignored, "каталог static/ не исключён из git"


def test_static_serving_is_enabled_in_project_config():
    """Без `server.enableStaticServing` адреса `/app/static/...` не работают.

    Флаг выключен по умолчанию: без него приложение отдаёт вместо файла
    SPA-оболочку Streamlit с кодом 200, и поломка выглядит загадочно.
    """
    config = (ROOT / ".streamlit" / "config.toml").read_text(encoding="utf-8")
    assert "enableStaticServing = true" in config


def test_graph_component_uses_st_iframe_not_the_deprecated_one():
    """`components.iframe` помечен к удалению после 2026-06-01."""
    source = COMPONENT.read_text(encoding="utf-8")
    assert "components.iframe" not in source
    assert "st.iframe(" in source


# --------------------------------------------------- 1b. меньше перерисовки


def test_no_border_container_wraps_each_result():
    """Рамка на каждую найденную запись — по блоку перерисовки на запись."""
    source = APP.read_text(encoding="utf-8")
    assert "with st.container(border=True):" not in source, (
        "вернулись рамки вокруг каждой записи: именно они давали белую вспышку"
    )


def test_graph_is_not_rebuilt_on_every_rerun():
    """Сборка графа вынесена из пути отрисовки: рисуем готовый из session_state."""
    source = APP.read_text(encoding="utf-8")
    assert "def _render_graph_panel()" in source
    panel = source[source.index("def _render_graph_panel()"):]
    panel_body = panel[: panel.index("\nwith ") if "\nwith " in panel else 2000]
    assert "build_evidence_graph(" not in panel_body, (
        "граф снова собирается при отрисовке, а не берётся готовым"
    )
    assert 'st.session_state["evidence_graph_data"] = graph_data' in source


# ------------------------------------------- 2. длинный текст влезает в ячейку


def test_official_indications_is_not_printed_through_metric():
    """`st.metric` крупный шрифт + перенос по словам = обрезанная ячейка."""
    source = APP.read_text(encoding="utf-8")
    assert 'col.metric(label, count if key != "official_indications" else "внешняя проверка")' not in source
    assert "**Официальные показания:**" not in source  # подпись собирается из словаря
    assert "summary_parts.append" in source


# --------------------------------------------------------- 3. поиск параллельный


class _FakeAgent:
    """Источник, который «отвечает» через заданную задержку."""

    def __init__(self, source_id: str, delay: float, items: list[dict] | None = None):
        self.SOURCE_ID = source_id
        self.delay = delay
        self.items = items or []

    def fetch(self, topics, rows, date_from, date_to):
        time.sleep(self.delay)
        return list(self.items)


@pytest.fixture
def fake_sources(monkeypatch):
    def install(mapping):
        monkeypatch.setattr(scraper, "SOURCES", mapping)

    return install


def test_sources_are_queried_in_parallel(fake_sources):
    """Время ответа — максимум по источникам, а не сумма.

    Три источника по 0.4 с: параллельно ≈0.4 с, последовательно 1.2 с. Порог
    0.9 с отделяет одно от другого с запасом на медленную машину.
    """
    fake_sources({sid: _FakeAgent(sid, 0.4) for sid in ("a", "b", "c")})
    started = time.perf_counter()
    outcome = scraper._fetch_sources(["a", "b", "c"], ["тест"], 5, date(2020, 1, 1), date(2026, 1, 1))
    elapsed = time.perf_counter() - started
    assert [sid for sid, _ in outcome] == ["a", "b", "c"], "порядок источников изменился"
    assert elapsed < 0.9, f"источники опрашивались последовательно: {elapsed:.2f} с"


def test_broken_source_does_not_lose_the_others(fake_sources):
    """Один упавший источник — диагностика, а не пустой ответ целиком."""
    class Broken:
        SOURCE_ID = "broken"

        def fetch(self, *args, **kwargs):
            raise RuntimeError("сеть недоступна")

    fake_sources({"ok": _FakeAgent("ok", 0.0), "broken": Broken()})
    result = scraper.get_new_items(
        topics=["тест"],
        sources=["ok", "broken"],
        rows=5,
        skip_seen=False,
        save_history=False,
        date_from=date(2020, 1, 1),
        date_to=date(2026, 1, 1),
    )
    assert result.source_statuses["broken"] == "error"
    assert result.source_statuses.get("ok") == "ok"
    assert any(error["source"] == "broken" for error in result.errors)


def test_single_source_takes_the_sequential_path(fake_sources):
    """Один источник не должен поднимать пул потоков ради одной задачи."""
    fake_sources({"only": _FakeAgent("only", 0.0)})
    outcome = scraper._fetch_sources(["only"], ["тест"], 5, date(2020, 1, 1), date(2026, 1, 1))
    assert len(outcome) == 1 and outcome[0][0] == "only"
