from __future__ import annotations

import socket
import subprocess
import sys
import time
from pathlib import Path

from streamlit.testing.v1 import AppTest

from mcp_client import clear_external_cache

ROOT = Path(__file__).resolve().parents[1]


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _wait_for_port(port: int, process: subprocess.Popen, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError("The local Streamable HTTP fixture exited before opening its port")
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return
        except OSError:
            time.sleep(0.1)
    raise TimeoutError("The local Streamable HTTP fixture did not start")


def test_sidebar_other_section_opens_standalone_tetris():
    app = AppTest.from_file(str(ROOT / "streamlit_app.py")).run(timeout=30)
    assert not app.exception, [error.message for error in app.exception]
    section = next(widget for widget in app.radio if widget.label == "Раздел")
    assert "Прочее" in section.options

    section.set_value("Прочее").run(timeout=30)

    assert not app.exception, [error.message for error in app.exception]
    assert app.session_state["app_section"] == "Прочее"
    assert any("Тетрис" in element.value for element in app.subheader)
    game = (ROOT / "tetris.html").read_text(encoding="utf-8")
    assert "id=\"board\"" in game
    assert "data-action=\"restart\"" in game
    assert "requestAnimationFrame" in game
    assert "pubmed" not in game.casefold()


def test_streamlit_schema_form_calls_real_stdio_mcp_and_shows_trace():
    app = AppTest.from_file(str(ROOT / "streamlit_app.py")).run(timeout=30)
    assert not app.exception, [error.message for error in app.exception]
    source_picker = next(widget for widget in app.radio if widget.label == "Источник инструментов")
    assert source_picker.value == "stdio"
    assert any("PubMed" in option for option in source_picker.options)
    assert [widget.label for widget in app.number_input] == ["Масса тела, кг", "Рост, см", "Возраст, лет"]

    next(widget for widget in app.button if widget.label == "Подставить пример").click().run(timeout=30)
    assert [widget.value for widget in app.number_input] == [70, 175, 32]
    next(widget for widget in app.button if widget.label == "Очистить поля").click().run(timeout=30)
    assert [widget.value for widget in app.number_input] == [None, None, None]
    next(widget for widget in app.button if widget.label == "Подставить пример").click().run(timeout=30)
    app.form_submit_button[0].click().run(timeout=30)

    assert not app.exception, [error.message for error in app.exception]
    assert any("Инструмент вызван по MCP-протоколу" in message.value for message in app.success)
    assert any(expander.label == "Инспектор JSON-RPC MCP" for expander in app.expander)
    assert any("calculate_bmi" in str(element.value) for element in app.json)
    assert [widget.label for widget in app.get("download_button")] == ["Скачать результат JSON"]


def test_tool_search_accepts_english_and_russian_aliases():
    app = AppTest.from_file(str(ROOT / "streamlit_app.py")).run(timeout=30)
    search = next(widget for widget in app.text_input if widget.label == "Поиск по инструментам")

    search.set_value("glomerular filtration").run(timeout=30)
    assert not app.exception, [error.message for error in app.exception]
    tool_selector = next(widget for widget in app.selectbox if widget.label == "Выберите MCP-инструмент")
    assert len(tool_selector.options) == 1
    assert "calculate_egfr_ckd_epi_2021" in tool_selector.options[0]

    search = next(widget for widget in app.text_input if widget.label == "Поиск по инструментам")
    search.set_value("ИМТ").run(timeout=30)
    tool_selector = next(widget for widget in app.selectbox if widget.label == "Выберите MCP-инструмент")
    assert len(tool_selector.options) == 1
    assert "calculate_bmi" in tool_selector.options[0]


def test_boolean_fields_use_checkboxes_and_send_false_or_true_through_mcp():
    app = AppTest.from_file(str(ROOT / "streamlit_app.py")).run(timeout=30)
    tool_selector = next(widget for widget in app.selectbox if widget.label == "Выберите MCP-инструмент")
    option = next(label for label in tool_selector.options if "calculate_cha2ds2_vasc_va" in label)
    tool_selector.set_value(option).run(timeout=30)

    assert {widget.label for widget in app.checkbox} >= {
        "Сердечная недостаточность",
        "Артериальная гипертензия",
        "Сахарный диабет",
    }
    next(widget for widget in app.checkbox if widget.label == "Артериальная гипертензия").set_value(True)
    next(widget for widget in app.number_input if widget.label == "Возраст, лет").set_value(75)
    app.form_submit_button[0].click().run(timeout=30)

    assert not app.exception, [error.message for error in app.exception]
    arguments = app.session_state["mcp_last_call"]["arguments"]
    assert arguments["hypertension"] is True
    assert arguments["diabetes"] is False
    assert app.session_state["mcp_last_call"]["result"]["value"]["CHA2DS2-VA"] == 3


def test_news2_example_shows_a_readable_component_breakdown():
    app = AppTest.from_file(str(ROOT / "streamlit_app.py")).run(timeout=30)
    tool_selector = next(widget for widget in app.selectbox if widget.label == "Выберите MCP-инструмент")
    option = next(label for label in tool_selector.options if "calculate_news2" in label)
    tool_selector.set_value(option).run(timeout=30)
    next(widget for widget in app.button if widget.label == "Подставить пример").click().run(timeout=30)
    app.form_submit_button[0].click().run(timeout=30)

    assert not app.exception, [error.message for error in app.exception]
    assert app.session_state["mcp_last_call"]["result"]["value"] == 6
    table = app.get("table")[0].value
    assert list(table["Показатель"]) == [
        "Частота дыхания",
        "SpO₂",
        "Дополнительный кислород",
        "Систолическое давление",
        "Частота пульса",
        "Сознание",
        "Температура",
    ]
    assert list(table["Баллы"]) == [2, 1, 0, 1, 1, 0, 1]


def test_pubmed_ui_requires_explicit_no_patient_data_confirmation(monkeypatch):
    port = _free_port()
    process = subprocess.Popen(
        [sys.executable, str(ROOT / "tests" / "fake_pubmed_server.py"), "--port", str(port)],
        cwd=ROOT,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        _wait_for_port(port, process)
        monkeypatch.setenv("PUBMED_MCP_URL", f"http://127.0.0.1:{port}/mcp")
        clear_external_cache()
        app = AppTest.from_file(str(ROOT / "streamlit_app.py")).run(timeout=30)
        next(widget for widget in app.radio if widget.label == "Источник инструментов").set_value("external").run(timeout=30)
        assert not app.exception, [error.message for error in app.exception]
        external_options = app.selectbox[0].options
        assert any("pubmed_search_articles" in str(option) for option in external_options)
        assert any("pubmed_fetch_articles" in str(option) for option in external_options)
        assert any("pubmed_fetch_fulltext" in str(option) for option in external_options)
        assert any("pubmed_format_citations" in str(option) for option in external_options)
        assert any("pubmed_find_related" in str(option) for option in external_options)
        assert any("pubmed_database_info" in str(option) for option in external_options)
        search_tool = next(option for option in external_options if "pubmed_search_articles" in str(option))
        app.selectbox[0].set_value(search_tool).run(timeout=30)

        next(widget for widget in app.button if widget.label == "Подставить пример").click().run(timeout=30)
        query = next(widget for widget in app.text_input if widget.label == "Поисковый запрос")
        assert query.value == "NEWS2 validation"
        assert not next(widget for widget in app.checkbox if "нет данных пациента" in widget.label).value
        app.form_submit_button[0].click().run(timeout=30)
        assert any("подтвердите" in error.value.lower() for error in app.error)
        assert not app.success

        confirmation = next(widget for widget in app.checkbox if "нет данных пациента" in widget.label)
        confirmation.set_value(True)
        app.form_submit_button[0].click().run(timeout=30)
        assert not app.exception, [error.message for error in app.exception]
        assert any("Инструмент вызван по MCP-протоколу" in message.value for message in app.success)
        call = app.session_state["mcp_last_call"]
        result = call["result"]
        assert result["totalCount"] == 124
        assert len(result["pmids"]) == 20
        assert len(result["summaries"]) == 5
        assert any("Краткие карточки доступны для 5 из 20 PMID" in widget.value for widget in app.info)
        assert app.metric[0].label == "Найдено в базе"
        assert app.metric[0].value == "124"
        assert any("Synthetic fixture: NEWS2 validation" in widget.value for widget in app.markdown)
        assert any(
            "Example A, Example B" in widget.value
            and "Journal of Test Results" in widget.value
            and "2025-01" in widget.value
            for widget in app.caption
        )
        assert call["article_abstracts"]["37806223"].startswith("The synthetic study evaluates")
        assert "abstractText" not in result["summaries"][0]
        assert call["abstract_fetch_requested"] == 5
        assert call["abstract_fetch_count"] == 5
        assert sum(
            event.get("message", {}).get("method") == "tools/call" for event in call["trace"]
        ) == 2
        assert any("Краткое описание из аннотации" in widget.value for widget in app.markdown)
        assert any("Sumy LSA" in widget.value for widget in app.caption)
        assert any("Аннотации для карточек дополнительно получены" in widget.value for widget in app.caption)
        import translator

        monkeypatch.setattr(translator, "translate_text", lambda text, target: "Перевод готов сразу")
        translate_button = next(
            button for button in app.button if button.label == "Перевести аннотацию на русский"
        )
        translate_button.click().run(timeout=30)
        assert not app.exception, [error.message for error in app.exception]
        assert any(widget.value == "Перевод готов сразу" for widget in app.text)
        link_labels = {widget.label for widget in app.link_button}
        assert {"Открыть эти результаты в PubMed", "PubMed", "DOI"} <= link_labels
        assert any(expander.label == "Инспектор JSON-RPC MCP" for expander in app.expander)
        assert any(expander.label == "Технический JSON-ответ" for expander in app.expander)
        assert not next(widget for widget in app.checkbox if "нет данных пациента" in widget.label).value

        app.form_submit_button[0].click().run(timeout=30)
        assert any("подтвердите" in error.value.lower() for error in app.error)
        assert not any(expander.label == "Последний результат" for expander in app.expander)
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def test_pubmed_citation_tool_uses_multi_format_form_and_readable_result(monkeypatch):
    port = _free_port()
    process = subprocess.Popen(
        [sys.executable, str(ROOT / "tests" / "fake_pubmed_server.py"), "--port", str(port)],
        cwd=ROOT,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        _wait_for_port(port, process)
        monkeypatch.setenv("PUBMED_MCP_URL", f"http://127.0.0.1:{port}/mcp")
        clear_external_cache()
        app = AppTest.from_file(str(ROOT / "streamlit_app.py")).run(timeout=30)
        next(widget for widget in app.radio if widget.label == "Источник инструментов").set_value("external").run(timeout=30)
        selector = next(widget for widget in app.selectbox if widget.label == "Выберите MCP-инструмент")
        option = next(label for label in selector.options if "pubmed_format_citations" in label)
        selector.set_value(option).run(timeout=30)
        assert not app.exception, [error.message for error in app.exception]
        assert any(widget.label == "Формат цитирования" for widget in app.multiselect)

        next(widget for widget in app.button if widget.label == "Подставить пример").click().run(timeout=30)
        confirmation = next(widget for widget in app.checkbox if "нет данных пациента" in widget.label)
        confirmation.set_value(True)
        app.form_submit_button[0].click().run(timeout=30)

        assert not app.exception, [error.message for error in app.exception]
        arguments = app.session_state["mcp_last_call"]["arguments"]
        assert arguments == {"pmids": ["37806223"], "format": ["apa"]}
        assert "Example citation in APA format." in "\n".join(widget.value for widget in app.markdown)
        assert any(expander.label == "Технический JSON-ответ" for expander in app.expander)
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
