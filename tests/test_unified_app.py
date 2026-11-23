from pathlib import Path

from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]


def test_unified_entry_renders_tracker_and_declares_both_modules():
    app = AppTest.from_file(str(ROOT / "app.py")).run(timeout=60)

    assert not app.exception, [error.message for error in app.exception]
    assert any("Трекер медицинских публикаций" in item.value for item in app.markdown)
    source = (ROOT / "app.py").read_text(encoding="utf-8")
    assert "Лекция_3" in source
    assert "practical2" in source
    assert (ROOT / "home.py").is_file()
    assert (ROOT / "requirements.txt").is_file()

    calculators = app.switch_page("practical2/streamlit_app.py").run(timeout=60)
    assert not calculators.exception, [error.message for error in calculators.exception]
    assert any(widget.label == "Выберите MCP-инструмент" for widget in calculators.selectbox)

    tracker = calculators.switch_page("Лекция_3/streamlit_app.py").run(timeout=60)
    assert not tracker.exception, [error.message for error in tracker.exception]
    assert any("Трекер медицинских публикаций" in item.value for item in tracker.markdown)
