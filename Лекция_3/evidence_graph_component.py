"""Local Streamlit custom component for the interactive Three.js evidence graph."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import streamlit.components.v1 as components

_COMPONENT = components.declare_component(
    "medical_evidence_graph",
    path=str(Path(__file__).with_name("evidence_graph_static")),
)


def evidence_graph(graph_data: dict, *, height: int = 760, key: str = "evidence_graph"):
    """Render the local 3D graph and return the selected node event, if any."""
    canonical = json.dumps(graph_data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    render_key = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:20]
    return _COMPONENT(
        graph_data=graph_data,
        render_key=render_key,
        height=max(690, min(920, int(height))),
        key=key,
        default=None,
    )
