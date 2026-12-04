"""Показ локального графа в изолированном кадре Streamlit.

Почему не `components.html(html)`, как было раньше. `components.html` вставляет
всё содержимое в iframe **строкой** при каждом перезапуске скрипта, то есть на
любое нажатие кнопки, смену вкладки и ввод в поле. Внутри — собранный бандл
d3-force-3d (58 КБ) и данные графа. Браузер каждый раз пересоздаёт документ,
заново разбирает и исполняет 58 КБ JavaScript и заново считает раскладку
вершин: экран белеет, граф «прыгает», а клики в других вкладках ощущаются
залипающими.

Теперь в iframe попадает только маленький загрузчик (пара килобайт): он
подгружает бандл один раз (кеш браузера) и забирает данные отдельным файлом,
меняющимся только когда меняется сам граф. Повторный прогон отдаёт тот же URL
и те же данные — браузер перерисовывает iframe, но не пересчитывает ничего.

Приём безопасен по данным: и оболочка, и данные, и бандл лежат **внутри**
каталога `static/` проекта. Ничего из пользовательского запроса в URL не
уходит — имя файла это хеш содержимого, а не текст вопроса.
"""

from __future__ import annotations

import atexit
import hashlib
import json
import shutil
from pathlib import Path

import streamlit as st

STATIC_DIR = Path(__file__).with_name("evidence_graph_static")
# Streamlit раздаёт `/app/static/<путь>` из каталога `static` рядом с ГЛАВНЫМ
# скриптом (`st.file_util.get_app_static_dir`). Главный скрипт — корневой
# `app.py`, поэтому каталог общий для всего проекта, а не для `Лекция_3`.
APP_STATIC_ROOT = Path(__file__).resolve().parents[1] / "static"
ASSET_DIR = APP_STATIC_ROOT / "evidence_graph"

# Имена, под которыми файлы видны в браузере. Streamlit раздаёт всё из
# `static/` по адресу `app/static/...` — без роутов и без сервера.
SHELL_NAME = "shell.html"
BUNDLE_NAME = "bundle.js"
DATA_NAME = "data.json"


STATIC_PREFIX = "app/static/evidence_graph/"

# Адрес бандла внутри оболочки. Оболочка и бандл лежат в одном каталоге, поэтому
# путь относительный: так он работает и на localhost, и за прокси, и с baseUrl.
SHELL_BUNDLE = "bundle.js"


def _asset_url(name: str, *, absolute: bool = False) -> str:
    """URL ассета внутри приложения.

    Относительная форма годится для `fetch()` из оболочки, абсолютная — для
    `st.iframe`, который принимает только полный адрес. База берётся из
    `st.context.url`: так адрес остаётся верным и на `localhost:8501`, и за
    прокси, и в превью, где порт и хост другие. Порт в коде не хардкодится.
    """
    relative = f"{STATIC_PREFIX}{name}"
    if not absolute:
        return relative
    try:
        base = str(st.context.url or "").split("?")[0]
    except Exception:  # noqa: BLE001 - вне контекста запроса базы просто нет
        base = ""
    # Без базы отдаём путь от корня (`/app/static/...`): `st.iframe` принимает
    # относительный адрес только в такой форме, иначе считает строку HTML.
    return f"{base}/{relative}" if base else f"/{relative}"


DATA_SUBDIR = "evidence_graph_data"


def _write_asset(name: str, content: bytes, *, subdir: str = "") -> str:
    """Положить ассет, если такого ещё нет. Возвращает имя файла.

    Имя для данных — хеш содержимого, поэтому один и тот же граф не плодит
    копии, а изменившийся граф не отдаётся из кеша браузера.
    """
    directory = ASSET_DIR / subdir if subdir else ASSET_DIR
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / name
    if not target.exists() or target.read_bytes() != content:
        target.write_bytes(content)
    return name


def data_asset_name(graph_data: dict) -> str:
    payload = json.dumps(graph_data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
    name = f"data-{digest}.json"
    _write_asset(name, payload.encode("utf-8"), subdir=DATA_SUBDIR)
    return name


def _shell_html(height: int, bundle_size: int = 0) -> str:
    return f"""<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
  html, body {{ margin: 0; padding: 0; height: 100%; background: transparent; }}
  #evidence-graph-root {{ height: {height}px; }}
  #evidence-graph-fallback {{
    font: 14px/1.5 system-ui, sans-serif; color: #3F3A33;
    padding: 16px; }}
</style>
</head>
<body>
<div id="evidence-graph-root"></div>
<div id="evidence-graph-fallback">Загружаем карту связей…</div>
<script>
(function () {{
  var root = document.getElementById('evidence-graph-root');
  var fallback = document.getElementById('evidence-graph-fallback');
  var params = new URLSearchParams(window.location.search);
  var dataName = params.get('data');
  if (!dataName) {{
    fallback.textContent = 'Данные графа не переданы.';
    return;
  }}
  // Адрес бандла — ОТНОСИТЕЛЬНЫЙ и считается от самой оболочки, а не от корня
  // приложения. `app/static/evidence_graph/...` здесь давал 404: браузер
  // склеивал его с адресом оболочки и получалось
  // `/app/static/evidence_graph/app/static/evidence_graph/bundle.js`.
  Promise.all([
    fetch('{SHELL_BUNDLE}?v={bundle_size}',  {{ cache: 'force-cache' }}).then(function (r) {{
      if (!r.ok) throw new Error('bundle ' + r.status);
      return r.text();
    }}),
    fetch('evidence_graph_data/' + encodeURIComponent(dataName), {{ cache: 'force-cache' }})
      .then(function (r) {{
        if (!r.ok) throw new Error('data ' + r.status);
        return r.json();
      }})
  ]).then(function (parts) {{
    var bundle = parts[0];
    var data = parts[1];
    var payload = document.createElement('div');
    payload.id = 'evidence-graph-data';
    payload.hidden = true;
    payload.textContent = JSON.stringify(data);
    document.body.appendChild(payload);
    fallback.remove();
    var script = document.createElement('script');
    script.textContent = bundle;
    document.body.appendChild(script);
  }}).catch(function (error) {{
    fallback.textContent = 'Не удалось показать карту связей: ' + error.message;
  }});
}})();
</script>
</body>
</html>
"""


def _prepare_assets() -> str:
    """Создать оболочку, бандл и подкаталог с данными. Возвращает имя оболочки."""
    bundle_bytes = (STATIC_DIR / "evidence_graph_bundle.js").read_bytes()
    _write_asset(BUNDLE_NAME, bundle_bytes)
    # Данные лежат в подкаталоге: у Streamlit нет параметра пути, только имени
    # файла, поэтому «имя» — это `evidence_graph_data/data-<хеш>.json`.
    (ASSET_DIR / DATA_SUBDIR).mkdir(parents=True, exist_ok=True)
    shell = SHELL_NAME
    _write_asset(shell, _shell_html(920, len(bundle_bytes)).encode("utf-8"))
    return shell


def _cleanup() -> None:
    """Убрать за собой при выходе: статика не должна копиться в репозитории.

    Удаляются только файлы, созданные этим модулем, и только если каталог не
    содержит ничего постороннего. Ошибки глушим: уборка не должна ломать выход.
    """
    try:
        if ASSET_DIR.is_dir():
            shutil.rmtree(ASSET_DIR, ignore_errors=True)
    except Exception:  # noqa: BLE001 - уборка best-effort, не влияет на работу
        pass


atexit.register(_cleanup)


def evidence_graph(graph_data: dict, *, height: int = 760, key: str = "evidence_graph") -> None:
    """Встроить граф вместе с его данными; выбор вершины обрабатывает сам интерфейс."""
    del key  # Оставлено в сигнатуре для совместимости вызовов со старой версией.
    shell = _prepare_assets()
    data_name = data_asset_name(graph_data)
    src = (
        f"{_asset_url(shell, absolute=True)}"
        f"?data={data_name}"
        # Разные графы на одной странице не должны делить кеш iframe.
        f"&v={hashlib.sha256(data_name.encode()).hexdigest()[:8]}"
    )
    st.iframe(src, height=max(690, min(920, int(height))))


def invalidate() -> None:
    """Точка для тестов: забыть созданные ассеты."""
    _cleanup()


__all__ = ["evidence_graph", "invalidate", "data_asset_name", "ASSET_DIR"]
