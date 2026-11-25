"""Показ локального графа в изолированном кадре Streamlit."""

from __future__ import annotations

import base64
import json
from pathlib import Path

import streamlit.components.v1 as components

STATIC_DIR = Path(__file__).with_name("evidence_graph_static")


def evidence_graph(graph_data: dict, *, height: int = 760, key: str = "evidence_graph") -> None:
    """Встроить граф вместе с его данными; выбор вершины обрабатывает сам интерфейс."""
    del key  # Оставлено в сигнатуре для совместимости вызовов со старой версией.
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    bundle = (STATIC_DIR / "evidence_graph_bundle.js").read_text(encoding="utf-8")
    encoded_data = base64.b64encode(
        json.dumps(graph_data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ).decode("ascii")

    data_placeholder = '<div id="evidence-graph-data" hidden></div>'
    script_placeholder = '<script src="./evidence_graph_bundle.js"></script>'
    if data_placeholder not in html or script_placeholder not in html:
        raise RuntimeError("Не найден шаблон встроенного графа.")

    html = html.replace(
        data_placeholder,
        f'<div id="evidence-graph-data" hidden>{encoded_data}</div>',
        1,
    )
    html = html.replace(script_placeholder, f"<script>{bundle}</script>", 1)
    components.html(html, height=max(690, min(920, int(height))), scrolling=False)
