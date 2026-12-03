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


def test_gigachat_url_is_the_default_not_a_fallback(monkeypatch):
    """Пользователь просил адрес GigaChat по умолчанию, а не как аварийный вариант."""
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    app = AppTest.from_file(str(ROOT / "app.py")).run(timeout=60)
    if app.radio(key="rag_provider").value != "gigachat":
        app.radio(key="rag_provider").set_value("gigachat").run(timeout=60)
    assert app.text_input(key="rag_base_url").value == "https://api.aistudio.giga.chat/v1"
    assert not app.exception, [error.message for error in app.exception]

    # Кнопка возвращает адрес, если врач его случайно стёр или перепутал.
    app.text_input(key="rag_base_url").set_value("http://localhost:1337/v1").run(timeout=60)
    app.button(key="rag_fix_gigachat_url").click().run(timeout=60)
    assert app.text_input(key="rag_base_url").value == "https://api.aistudio.giga.chat/v1"


def test_example_buttons_fill_inputs_for_every_tab():
    """Демонстрация должна запускаться в один клик, а не вводом с клавиатуры."""
    app = AppTest.from_file(str(ROOT / "app.py")).run(timeout=60)
    for button_key in (
        "fill_radar_example",
        "fill_literature_example",
        "fill_medication_example",
        "fill_drug_card_example",
        "fill_compare_example",
        "fill_contradiction_example",
    ):
        assert any(button.key == button_key for button in app.button), button_key
    app.button(key="fill_drug_card_example").click().run(timeout=60)
    assert app.text_input(key="drug_card_name").value == "metformin"
    assert "метформин" in app.text_area(key="drug_card_synonyms").value
    app.button(key="fill_compare_example").click().run(timeout=60)
    assert app.text_input(key="compare_b").value == "semaglutide"
    app.button(key="fill_contradiction_example").click().run(timeout=60)
    assert "метформин" in app.text_input(key="contradiction_topic").value
    assert not app.exception, [error.message for error in app.exception]


def test_offline_demo_question_runs_without_network_or_key(monkeypatch):
    """«Демо-вопрос» должен показать весь контур на машине без интернета."""
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    monkeypatch.delenv("GIGACHAT_API_KEY", raising=False)
    app = AppTest.from_file(str(ROOT / "app.py")).run(timeout=60)
    app.checkbox(key="rag_offline").set_value(True).run(timeout=60)
    app.button(key="fill_rag_demo").click().run(timeout=60)
    assert app.text_area(key="rag_question").value.startswith("Что известно о влиянии метформина")
    app.button(key="run_rag").click().run(timeout=120)
    assert not app.exception, [error.message for error in app.exception]
    result = app.session_state["rag_result"]
    assert result["offline"] is True
    assert result["fragments"]


def test_localhost_base_url_does_not_survive_a_switch_to_gigachat(monkeypatch):
    """Главная жалоба: «localhost:1337 у GigaChat всё ещё ставится».

    Адрес — свойство провайдера. Переключение с локальной модели на GigaChat и
    обратно не должно оставлять в поле чужой сервер, даже если LLM_BASE_URL
    прописан в окружении.
    """
    monkeypatch.setenv("LLM_BASE_URL", "http://localhost:1337/v1")
    monkeypatch.delenv("GIGACHAT_API_KEY", raising=False)
    app = AppTest.from_file(str(ROOT / "app.py")).run(timeout=60)

    app.radio(key="rag_provider").set_value("gigachat").run(timeout=60)
    assert app.text_input(key="rag_base_url").value == "https://api.aistudio.giga.chat/v1"
    # Проигнорированную переменную окружения называем вслух, а не молча.
    assert any("LLM_BASE_URL" in item.value for item in app.caption)

    app.radio(key="rag_provider").set_value("yandex").run(timeout=60)
    assert app.text_input(key="rag_base_url").value == "https://llm.api.cloud.yandex.net/v1"

    app.radio(key="rag_provider").set_value("local").run(timeout=60)
    app.selectbox(key="rag_local_preset").set_value("ollama").run(timeout=60)
    assert app.text_input(key="rag_base_url").value == "http://localhost:11434/v1"

    app.radio(key="rag_provider").set_value("gigachat").run(timeout=60)
    assert app.text_input(key="rag_base_url").value == "https://api.aistudio.giga.chat/v1"
    assert not app.exception, [error.message for error in app.exception]


def test_zero_result_run_explains_what_was_searched(monkeypatch):
    """Нулевая выдача не должна выглядеть как «система сломалась».

    Пользователь получил 0 записей и не мог понять причину. Теперь видно, какие
    понятия распознаны в вопросе и какие строки ушли в источники.
    """
    app = AppTest.from_file(str(ROOT / "app.py")).run(timeout=60)
    app.session_state["rag_result"] = {
        "question": "Что известно о влиянии метформина на сердечно-сосудистые исходы при диабете 2 типа?",
        "query_terms": ["metformin", "type 2 diabetes", "cardiovascular outcomes"],
        "concepts": {"drugs": ["metformin", "метформин"], "topics": ["type 2 diabetes"]},
        "records_found": 0,
        "records_dropped": 0,
        "fragments": [],
        "chunks_indexed": 0,
        "support": 0.0,
        "refused": False,
        "answer": "Во фрагментах нет ответа.",
        "citations": [],
        "citation_check": {"ok": True, "coverage": 0.0, "unknown": [], "uncited": []},
    }
    app.run(timeout=60)
    assert not app.exception, [error.message for error in app.exception]
    assert any("Распознано в вопросе" in item.value for item in app.caption)
    assert any("Ни один источник не вернул записей" in item.value for item in app.info)
    assert any("запросом ушли в источники" in item.label for item in app.expander)


def test_second_search_toggle_is_available_and_offline_run_skips_it(monkeypatch):
    """Второй поиск — отдельная галочка, и в офлайн-демо модель не вызывается."""
    monkeypatch.setenv("GIGACHAT_API_KEY", "demo")
    app = AppTest.from_file(str(ROOT / "app.py")).run(timeout=60)
    assert app.checkbox(key="rag_model_queries").value is True

    app.checkbox(key="rag_offline").set_value(True).run(timeout=60)
    app.button(key="fill_rag_demo").click().run(timeout=60)
    app.button(key="run_rag").click().run(timeout=120)
    assert not app.exception, [error.message for error in app.exception]
    result = app.session_state["rag_result"]
    assert result["query_synth"]["ok"] is False
    assert result["fragments"]


def test_root_pytest_run_excludes_the_incompatible_suite_but_does_not_hide_it():
    """`pytest` из корня должен работать — это команда из README.

    Было: pytest подхватывал `practical2/tests`, они импортируют свои модули как
    соседние, и сборка падала шестью `ModuleNotFoundError`. То есть документ
    обещал команду, которая не работала.

    Проверка держит два свойства сразу:
      1. корневой conftest исключает `practical2` — иначе команда падает;
      2. `practical2` не теряется: он запускается из своей папки и входит в
         `tools/run_all_tests.py`, иначе «зелёный корень» значил бы неполный прогон.
    """
    import sys

    conftest_text = (ROOT / "conftest.py").read_text(encoding="utf-8")
    assert "collect_ignore" in conftest_text
    assert "practical2" in conftest_text

    sys.path.insert(0, str(ROOT / "tools"))
    import run_all_tests

    suites = {path.resolve() for path, _args in run_all_tests.SUITES}
    assert (ROOT / "practical2").resolve() in suites, "practical2 выпал из полного прогона"
    assert ROOT.resolve() in suites


def test_practical2_suite_is_run_from_its_own_folder():
    """`practical2` запускается со своим рабочим каталогом, а не из корня.

    Именно рабочий каталог, а не путь в аргументах, делает импорт соседних
    модулей корректным.
    """
    import sys

    sys.path.insert(0, str(ROOT / "tools"))
    import run_all_tests

    for cwd, args in run_all_tests.SUITES:
        if cwd.name == "practical2":
            # Никаких путей внутри practical2: набор запускается целиком «здесь».
            assert not [arg for arg in args if "practical2" in arg]
            break
    else:
        raise AssertionError("набор practical2 пропал из раннера")
