import asyncio
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

import main
import mcp_client
import mcp_server
import mcp_service
import utils
from results import SearchResults, diagnostic
from tests.helpers import item

PROJECT = Path(__file__).resolve().parents[1]
EXPECTED_TOOLS = {
    "list_sources",
    "search_publications",
    "search_europepmc",
    "search_openalex",
    "search_arxiv",
    "search_archive",
    "search_habr",
    "search_minzdrav",
    "summarize_text",
    "resolve_drug_entity",
    "search_guideline_mentions",
    "build_evidence_subgraph",
    "get_entity_neighbors",
    "answer_evidence_question",
    "evaluate_retrieval",
    "find_contradictions",
    "build_contradiction_graph",
    "build_citation_graph",
    "verify_answer_claims",
    "list_skills",
    "read_skill",
    "run_skill",
    "check_package",
    # Инструменты справочного чата: стадия по СКФ и поиск по базе фрагментов.
    # Считаются на сервере, а не моделью, — поэтому торчат наружу по MCP.
    "egfr_stage",
    "search_reference",
}


def test_mcp_sdk_registration_is_required_not_a_passing_skip():
    tools = asyncio.run(mcp_server.mcp.list_tools())
    assert {tool.name for tool in tools} == EXPECTED_TOOLS
    schemas = {tool.name: tool.input_schema for tool in tools}
    assert schemas["summarize_text"]["properties"]["text"]["maxLength"] == 10000
    # Новые инструменты обязаны отклонять выход за границы, а не молча обрезать.
    assert schemas["find_contradictions"]["properties"]["limit"]["maximum"] == 50
    assert schemas["build_citation_graph"]["properties"]["max_nodes"]["maximum"] == 500
    # Скиллы выставляются наружу, но вход ограничен, а имя ограничено по длине.
    assert schemas["read_skill"]["properties"]["name"]["maxLength"] == 64
    assert schemas["run_skill"]["properties"]["name"]["maxLength"] == 64


def test_real_stdio_discovery_and_russian_summary(monkeypatch, tmp_path):
    monkeypatch.setenv("TRACKER_DATA_DIR", str(tmp_path))

    async def exercise():
        state = await asyncio.wait_for(mcp_client.fetch_demo_state(), timeout=30)
        summary = await asyncio.wait_for(
            mcp_client.call_tool(
                "summarize_text",
                {
                    "text": "Агенты собирают публикации. Другой агент проверяет их релевантность. Результат показан пользователю.",
                    "max_sentences": 2,
                },
            ),
            timeout=30,
        )
        with pytest.raises(RuntimeError):
            await asyncio.wait_for(
                mcp_client.call_tool("search_europepmc", {"topics": ["diabetes"], "rows": 0}), timeout=30
            )
        return state, summary

    state, summary = asyncio.run(exercise())
    assert set(state["tool_names"]) == EXPECTED_TOOLS and len(state["sources"]) == 9
    assert summary["summary"] and summary["method"].startswith("sumy_lsa")
    assert not (tmp_path / "history.json").exists()


def test_ui_default_has_no_secret_endpoint_controls_or_shared_file_actions():
    app = AppTest.from_file(str(PROJECT / "streamlit_app.py"), default_timeout=15).run()
    assert not app.exception
    assert app.multiselect[0].value == ["europepmc", "openalex", "minzdrav"]
    assert len(app.multiselect[0].options) == 9
    # Панель перевода — единственное место, где пользователь вводит ключ, и это
    # ключ сервиса перевода, а не endpoint модели. Всё остальное по-прежнему запрещено.
    assert all(widget.key.startswith("tracker_translate_") for widget in app.text_input), [
        widget.key for widget in app.text_input
    ]
    assert not [widget for widget in app.text_input if "base_url" in (widget.key or "") or "endpoint" in (widget.key or "")]
    labels = {button.label for button in app.button}
    assert "Сохранить в config.yaml" not in labels and "🗑 Очистить историю" not in labels
    assert app.radio[0].options == ["Локальный LSA (без LLM)"]


def test_ui_pipeline_roundtrip_and_session_only_history(monkeypatch):
    calls = []

    def process(**kwargs):
        calls.append(kwargs)
        return SearchResults(
            [
                item(
                    summary="A short abstract summary.",
                    summary_method="sumy_lsa_regex",
                    status="Резюме готово",
                ),
                item(
                    "minzdrav:test",
                    source="minzdrav",
                    title="Сахарный диабет",
                    summary="Карточка каталога.",
                    summary_method="metadata_only",
                    published="2026",
                    provenance_notice="Стороннее зеркало",
                    status="Метаданные",
                ),
            ],
            warnings=[diagnostic("minzdrav", "mirror_metadata_only", "Только метаданные зеркала.")],
            source_statuses={"europepmc": "ok", "minzdrav": "partial"},
        )

    monkeypatch.setattr(main, "process_items", process)
    app = AppTest.from_file(str(PROJECT / "streamlit_app.py"), default_timeout=15).run()
    next(c for c in app.checkbox if c.label == "Запоминать обработанные в этом сеансе").check().run()
    next(b for b in app.button if b.label == "Запустить поиск сейчас").click().run()
    assert not app.exception
    assert [metric.value for metric in app.metric] == ["2", "1", "1"]
    assert calls[0]["save_history"] is False and calls[0]["send"] is False
    assert calls[0]["session_history"] == [] and not utils.HISTORY_PATH.exists()
    assert app.session_state["seen_ids"] == ["europepmc:1", "minzdrav:test"]
    assert any("Только метаданные" in warning.value for warning in app.warning)


def test_ui_empty_outage_not_reported_as_successful_empty_search(monkeypatch):
    monkeypatch.setattr(
        main,
        "process_items",
        lambda **kwargs: SearchResults(
            errors=[diagnostic("europepmc", "down", "Источник недоступен.")],
            source_statuses={"europepmc": "error"},
        ),
    )
    app = AppTest.from_file(str(PROJECT / "streamlit_app.py"), default_timeout=15).run()
    next(b for b in app.button if b.label == "Запустить поиск сейчас").click().run()
    assert not app.exception and app.error
    assert any("не доказывает" in warning.value for warning in app.warning)


def test_mcp_config_generator_preserves_venv_interpreter(monkeypatch):
    # Импорт по пути, а не `from tools import mcp_config`: в `practical2` есть
    # свой `tools/mcp_config.py` с сервером `clinictools`, и после запуска
    # объединённого приложения (оно добавляет `practical2` в sys.path) имя
    # `tools` указывает на чужую копию. Тест проверяет именно наш генератор.
    import importlib.util

    path = PROJECT / "tools" / "mcp_config.py"
    spec = importlib.util.spec_from_file_location("lecture_mcp_config", path)
    mcp_config = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mcp_config)

    executable = str(PROJECT / ".venv" / "bin" / "python")
    monkeypatch.setattr(mcp_config.sys, "executable", executable)
    config = mcp_config.build_config()["mcpServers"]["publication-tracker"]
    assert config["command"] == executable
    assert Path(config["args"][0]).is_absolute() and Path(config["args"][0]).is_file()


def test_mcp_subprocess_environment_is_whitelisted(monkeypatch, tmp_path):
    monkeypatch.setenv("TRACKER_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENALEX_API_KEY", "synthetic")
    monkeypatch.setenv("UNRELATED_SERVER_SECRET", "must-not-forward")
    params = mcp_client._server_parameters()
    assert params.env["TRACKER_DATA_DIR"] == str(tmp_path)
    assert params.env["OPENALEX_API_KEY"] == "synthetic"
    assert "UNRELATED_SERVER_SECRET" not in params.env


def _canned_process(monkeypatch):
    monkeypatch.setattr(
        main,
        "process_items",
        lambda **kwargs: SearchResults(
            [
                item(
                    summary="A short abstract about diabetes care and outcomes in practice.",
                    summary_method="sumy_lsa_regex",
                    status="Резюме готово",
                ),
            ],
        ),
    )


def test_translate_button_translates_and_hides_summary(monkeypatch):
    import translator

    _canned_process(monkeypatch)
    monkeypatch.setattr(
        translator,
        "translate_with_provider",
        lambda text, target, source_lang="auto", session=None: {
            "text": "Короткое резюме про диабет.",
            "provider": "yandex",
            "provider_label": "Яндекс Переводчик",
            "external": True,
            "attempts": [{"provider": "yandex", "ok": True, "reason": "успех"}],
            "truncated": False,
            "chars": len(text),
        },
    )
    app = AppTest.from_file(str(PROJECT / "streamlit_app.py"), default_timeout=15).run()
    next(b for b in app.button if b.label == "Запустить поиск сейчас").click().run()
    assert not app.exception
    translate = next(b for b in app.button if b.label.startswith("Перевести резюме"))
    # Без ключа Яндекса подпись честно называет провайдера, который сработает.
    assert translate.label in {
        "Перевести резюме (на русский, Яндекс Переводчик)",
        "Перевести резюме (на русский, Google Translate)",
        "Перевести резюме (на русский, локальный переводчик (LibreTranslate))",
    }
    translate.click().run()
    assert not app.exception
    assert any("Короткое резюме про диабет." in info.value for info in app.info)
    hide = next(b for b in app.button if b.label == "Скрыть перевод")
    hide.click().run()
    assert not app.exception
    assert not any("Короткое резюме про диабет." in info.value for info in app.info)


def test_translate_button_failure_shows_warning_and_keeps_original(monkeypatch):
    import translator

    _canned_process(monkeypatch)

    def failing(text, target, source_lang="auto", session=None):
        raise translator.TranslatorUnavailable("Сервис перевода недоступен.")

    monkeypatch.setattr(translator, "translate_with_provider", failing)
    app = AppTest.from_file(str(PROJECT / "streamlit_app.py"), default_timeout=15).run()
    next(b for b in app.button if b.label == "Запустить поиск сейчас").click().run()
    next(b for b in app.button if b.label.startswith("Перевести резюме")).click().run()
    assert not app.exception
    assert any("Перевод недоступен" in warning.value for warning in app.warning)


def test_presentation_tab_is_available(monkeypatch):
    app = AppTest.from_file(str(PROJECT / "streamlit_app.py"), default_timeout=15).run()
    assert not app.exception
    assert [tab.label for tab in app.tabs][-1] == "Презентация"
    assert [tab.label for tab in app.tabs] == ["Поиск", "Провайдеры", "Схема агентов", "MCP", "Презентация"]


def _call_mcp_tool(app, tool):
    next(s for s in app.selectbox if s.key == "mcp_tool").set_value(tool).run()
    next(b for b in app.button if b.label == "Вызвать инструмент").click().run()


def test_mcp_sandbox_lists_sources_offline():
    app = AppTest.from_file(str(PROJECT / "streamlit_app.py"), default_timeout=15).run()
    assert not app.exception
    assert "MCP" in [tab.label for tab in app.tabs]
    _call_mcp_tool(app, "list_sources")
    assert not app.exception
    assert "europepmc" in next(iter(app.json)).value


def test_mcp_sandbox_summarize_text_uses_service(monkeypatch):
    monkeypatch.setattr(
        mcp_service,
        "summarize_text",
        lambda text, max_sentences=3: {
            "summary": "SUMMARY_MARK",
            "method": "sumy_lsa",
            "notice": "",
            "max_sentences": max_sentences,
        },
    )
    app = AppTest.from_file(str(PROJECT / "streamlit_app.py"), default_timeout=15).run()
    _call_mcp_tool(app, "summarize_text")
    assert not app.exception and "SUMMARY_MARK" in next(iter(app.json)).value


def test_mcp_sandbox_search_publications_uses_same_service(monkeypatch):
    monkeypatch.setattr(
        mcp_service,
        "search_publications",
        lambda topics, sources=None, rows=20, date_from=None, date_to=None: {
            "topics": topics,
            "sources": sources or [],
            "count": 1,
            "items": [{"identifier": "X_MARK"}],
        },
    )
    app = AppTest.from_file(str(PROJECT / "streamlit_app.py"), default_timeout=15).run()
    _call_mcp_tool(app, "search_publications")
    assert not app.exception and "X_MARK" in next(iter(app.json)).value


def test_mcp_sandbox_validation_error_is_shown_safely(monkeypatch):
    def explode(topics, sources=None, rows=20, date_from=None, date_to=None):
        raise ValueError("Поле «topics» должно быть непустым.")

    monkeypatch.setattr(mcp_service, "search_publications", explode)
    app = AppTest.from_file(str(PROJECT / "streamlit_app.py"), default_timeout=15).run()
    _call_mcp_tool(app, "search_publications")
    assert not app.exception
    assert any("topics" in warning.value for warning in app.warning)
