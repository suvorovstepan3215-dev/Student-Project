"""Unified entry point for the medical literature tracker and clinical tools."""

import sys
from pathlib import Path

import streamlit as st

ROOT = Path(__file__).resolve().parent
for _app_dir in (ROOT / "Лекция_3", ROOT / "practical2"):
    if str(_app_dir) not in sys.path:
        sys.path.insert(0, str(_app_dir))

evidence_page = st.Page(
    str(ROOT / "Лекция_3" / "evidence_app.py"),
    title="Навигатор по доказательствам",
    url_path="evidence-navigator",
    icon="🔎",
    default=True,
)
reference_page = st.Page(
    str(ROOT / "Лекция_3" / "reference_app.py"),
    title="Справочный чат",
    url_path="reference-chat",
    icon="💬",
)
tracker_page = st.Page(
    str(ROOT / "Лекция_3" / "streamlit_app.py"),
    title="Трекер публикаций",
    url_path="literature-search",
    icon="📚",
)
calculators_page = st.Page(
    str(ROOT / "practical2" / "streamlit_app.py"),
    title="Клинические калькуляторы и PubMed",
    url_path="clinical-tools",
    icon="🩺",
)
home_page = st.Page(
    "home.py",
    title="О проекте",
    icon="ℹ️",
)

navigation = st.navigation(
    {
        "Медицинская информация": [home_page, reference_page, evidence_page, tracker_page],
        "Клинические инструменты": [calculators_page],
    }
)
navigation.run()
