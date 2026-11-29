from pathlib import Path

from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]


def test_unified_entry_renders_evidence_navigator_and_declares_modules():
    app = AppTest.from_file(str(ROOT / "app.py")).run(timeout=60)

    assert not app.exception, [error.message for error in app.exception]
    assert any("Навигатор по доказательствам" in item.value for item in app.title)
    assert "Карта научных связей" in [tab.label for tab in app.tabs]
    assert "транслитерация" in app.text_area[0].help.lower()
    assert any(button.label == "Подставить пример запроса" for button in app.button)
    assert any(button.label == "Подставить пример темы" for button in app.button)
    assert any("Демонстрация графа" in item.value for item in app.markdown)
    sampled = app.button(key="fill_radar_example").click().run(timeout=60)
    assert sampled.text_area(key="radar_terms").value.startswith("сахарный диабет 2 типа")
    # Обращаемся по ключу, а не по индексу: новые вкладки добавляют свои виджеты,
    # и порядок мультиселектов больше не является частью контракта.
    assert len(app.multiselect(key="evidence_sources").options) == 9
    assert len(app.multiselect(key="evidence_sources").value) == 7
    source = (ROOT / "app.py").read_text(encoding="utf-8")
    assert "evidence_app.py" in source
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

    evidence = tracker.switch_page("Лекция_3/evidence_app.py").run(timeout=60)
    assert not evidence.exception, [error.message for error in evidence.exception]
    assert any("Навигатор по доказательствам" in item.value for item in evidence.title)
    assert "Карта научных связей" in [tab.label for tab in evidence.tabs]
    assert any("Это НЕ автоматическая проверка" in item.value for item in evidence.warning)


def test_switching_provider_resets_endpoint_so_a_pasted_key_reaches_gigachat():
    """Смена провайдера не должна оставлять localhost в поле адреса.

    Иначе врач выбирает GigaChat, вставляет ключ — и ключ уходит в локальный
    сервер, которого нет. Ошибка была настоящей, поэтому проверяется в UI.
    """
    app = AppTest.from_file(str(ROOT / "app.py")).run(timeout=60)
    app.radio(key="rag_provider").set_value("gigachat").run(timeout=60)
    config = app.session_state["rag_provider_config"]
    assert config["base_url"] == "https://api.aistudio.giga.chat/v1"
    assert config["model"] == "GigaChat-3-Pro"
    assert config["auth_scheme"] == "bearer"

    app.radio(key="rag_provider").set_value("local").run(timeout=60)
    assert app.session_state["rag_provider_config"]["base_url"].startswith("http://localhost")

    app.radio(key="rag_provider").set_value("gigachat").run(timeout=60)
    config = app.session_state["rag_provider_config"]
    assert config["base_url"] == "https://api.aistudio.giga.chat/v1"
    assert any(button.label == "Проверить подключение" for button in app.button)


def test_gigachat_panel_ignores_foreign_env_base_url(monkeypatch):
    """В поле Base URL не должно оставаться localhost от Atomic Chat.

    Пользователь видел «Провайдер: в контуре · модель: GigaChat-3-Lightning» и
    ConnectionRefusedError: адрес был от локальной модели. Проверяем, что
    окружение больше не подсовывает чужой адрес и что статус описывает
    выбранную модель, а не предыдущую.
    """
    monkeypatch.setenv("LLM_BASE_URL", "http://localhost:1337/v1")
    app = AppTest.from_file(str(ROOT / "app.py")).run(timeout=60)
    app.radio(key="rag_provider").set_value("gigachat").run(timeout=60)
    app.text_input(key="rag_gigachat_key").set_value("demo-key").run(timeout=60)

    assert app.text_input(key="rag_base_url").value == "https://api.aistudio.giga.chat/v1"
    config = app.session_state["rag_provider_config"]
    assert config["base_url"] == "https://api.aistudio.giga.chat/v1"
    assert config["model"].startswith("GigaChat-")
    assert any("вне контура" in caption.value for caption in app.caption if caption.value.startswith("Провайдер"))
    # Список «Локальный сервер» не должен показываться для облачного провайдера.
    assert not [widget for widget in app.selectbox if widget.key == "rag_local_preset"]
