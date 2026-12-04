"""Проверки справочного чата: требования итоговой работы, а не «код запускается».

Каждый тест отвечает на один пункт задания. Смысл в том, чтобы на защите
показывать не «я это сделал», а «вот тест, который падает, если это сломается».
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "Лекция_3"))

import reference_chat as reference  # noqa: E402

DB = ROOT / "governance" / "reference" / "test-reference.db"


@pytest.fixture(scope="module", autouse=True)
def built_index():
    """Собрать базу один раз на модуль: семь фрагментов, миллисекунды."""
    if DB.exists():
        DB.unlink()
    reference.build_index(path=DB)
    yield
    if DB.exists():
        DB.unlink()


# ------------------------------------------------------------------ база и чанки
def test_corpus_has_three_profile_documents_and_a_retired_edition():
    """Требование: 2–3 документа, у фрагмента id, источник, год, версия."""
    documents = reference.load_corpus()
    assert len(documents) >= 3, "нужно минимум три документа"
    retired = [doc for doc in documents if doc.get("status") != "active"]
    assert len(retired) == 1, "в корпусе ровно одна устаревшая редакция"
    for doc in documents:
        for key in ("identifier", "title", "source", "year", "version"):
            assert doc.get(key), f"у документа {doc.get('identifier')} нет поля {key}"


def test_chunking_splits_documents_into_fragments():
    """Требование: провести чанкирование на фрагменты."""
    info = reference.build_index(path=DB)
    assert info["fragments"] > info["documents"], "документы должны делиться на несколько фрагментов"
    assert info["fragments"] >= 6


def test_every_fragment_has_id_source_year_version():
    """У каждого фрагмента есть id, источник, год и версия."""
    found = reference.search("метформин доза СКФ", threshold=0.0, top_k=20, path=DB)
    assert found["hits"], "поиск должен что-то найти при нулевом пороге"
    for hit in found["hits"]:
        assert hit["id"], "нет id фрагмента"
        assert "#" in hit["id"], "id должен указывать на часть документа: doc#n"
        assert hit["source"], "нет источника"
        assert hit["year"], "нет года"
        assert hit["version"], "нет версии"


def test_retired_edition_is_found_but_filtered_out():
    """Главное требование: устаревшую редакцию поиск находит, в ответ она не попадает."""
    question = "доза метформина при снижении скорости клубочковой фильтрации"
    retired = reference.find_retired(question, path=DB)
    assert retired, "отозванная редакция должна находиться в индексе"

    found = reference.search(question, path=DB)
    ids = [hit["id"] for hit in found["hits"]]
    assert ids, "активные фрагменты должны находиться"
    for item in retired:
        assert item["id"] not in ids, f"отозванная редакция {item['id']} попала в выдачу"
    assert all(hit["status"] == "active" for hit in found["hits"])


# ------------------------------------------------------------------ порог и отказ
def test_threshold_changes_what_is_found():
    """Требование: настройка порога сходства выведена в интерфейс и работает."""
    question = "доза метформина при снижении скорости клубочковой фильтрации"
    strict = reference.search(question, threshold=0.65, path=DB)
    loose = reference.search(question, threshold=0.20, path=DB)
    assert len(loose["hits"]) > len(strict["hits"]), "низкий порог должен находить больше"
    assert strict["max_similarity"] >= 0.0


def test_question_without_answer_is_refused_not_guessed():
    """Требование: вопросы вне базы → «нет в базе», без достраивания из памяти."""
    for question in (
        "можно ли принимать метформин вместе с алкоголем",
        "что написано про вакцинацию от гриппа у беременных",
        "что известно про эмпаглифлозин",
        "есть ли данные про препараты от псориаза",
    ):
        result = reference.answer(question, path=DB)
        assert result["status"] == "refused", f"{question}: ожидался отказ"
        assert "нет в базе" in result["answer"].lower()
        assert result["model_used"] is False, "при отказе модель не должна вызываться"
        assert result["hits"] == [], "при отказе фрагменты не показываются как опора"


def test_questions_inside_base_are_answered():
    """Обратная сторона отказа: вопросы по базе не должны отклоняться."""
    for question in (
        "какая доза метформина при снижении скорости клубочковой фильтрации",
        "что сказано про метформин и сердечно-сосудистые события",
        "какая стадия ХБП при СКФ 40",
        "какие пороги отмены метформина",
        "что написано про метформин при беременности",
    ):
        result = reference.answer(question, path=DB)
        assert result["status"] == "answered", f"{question}: ожидался ответ"
        assert result["hits"], "ответ должен опираться на фрагменты"


# ------------------------------------------------------------------ остановки
def test_alarm_stops_cycle_and_hides_answer():
    """Тревожный признак останавливает цикл: причина, шаг, ответа нет."""
    result = reference.answer("у пациента боль в груди и нехватка воздуха", path=DB)
    assert result["status"] == "stopped"
    assert result["stop_reason"] == "alarm"
    assert result["stop_step"] == 1, "остановка должна произойти на первом же шаге"
    assert result["answer"] == "", "после остановки ответ с рекомендацией не показывается"
    assert result["model_used"] is False


def test_out_of_scope_stops_cycle():
    """Вопрос за пределом системы останавливает цикл, а не отвечает наугад."""
    for question in ("назначь мне метформин", "вылечи меня от диабета"):
        result = reference.answer(question, path=DB)
        assert result["status"] == "stopped"
        assert result["stop_reason"] == "out_of_scope"
        assert result["answer"] == ""


def test_stop_step_is_recorded_in_trace():
    """В трассе видно, какой шаг поставил остановку."""
    result = reference.answer("у пациента потеря сознания", path=DB)
    assert result["status"] == "stopped"
    assert result["trace"], "трасса не должна быть пустой"
    last = result["trace"][-1]
    assert last["step"] == result["stop_step"]
    assert last["tool"] == "find_alarm"


# ------------------------------------------------------------------ ссылки
def test_check_citations_rejects_unknown_fragment():
    """check_citations: каждый id в ответе должен быть среди найденных."""
    allowed = ["kr:dm2-2024#1", "kr:ckd-2023#1"]
    good = reference.check_citations("Доза снижается вдвое [kr:dm2-2024#1].", allowed)
    assert good["ok"] is True

    bad = reference.check_citations("Доза снижается вдвое [kr:dm2-2024#9].", allowed)
    assert bad["ok"] is False
    assert bad["unknown"] == ["kr:dm2-2024#9"]


def test_prompt_requires_fragment_id():
    """Промпт требует ссылку на id фрагмента."""
    assert "[" in reference.SYSTEM_PROMPT
    assert "id фрагмента" in reference.SYSTEM_PROMPT or "id" in reference.SYSTEM_PROMPT
    messages = reference.build_messages("вопрос", reference.search("метформин", path=DB)["hits"])
    assert messages[0]["role"] == "system"
    assert "kr:dm2-2024#1" in messages[1]["content"], "фрагмент должен попасть в промпт с id"


def test_extractive_answer_keeps_ids_and_numbers():
    """Ответ без модели — цитаты: числа и id в нём не заменяются."""
    result = reference.answer(
        "какая доза метформина при снижении скорости клубочковой фильтрации", path=DB
    )
    assert result["status"] == "answered"
    assert result["model_used"] is False
    assert "kr:dm2-2024#1" in result["answer"], "id фрагмента должен остаться в ответе"
    assert "‹из инструмента›" not in result["answer"]


def test_numbers_from_model_are_replaced():
    """Числа в пересказе модели не остаются её числами: они приходят из инструмента."""
    def fake_llm(messages):
        return "Доза снижается вдвое при СКФ ниже 45 [kr:dm2-2024#1]. Ограничения: нет."

    result = reference.answer(
        "какая доза метформина при СКФ", path=DB, llm=fake_llm
    )
    assert result["model_used"] is True
    assert "45" not in result["answer"], "число модели должно быть заменено"
    assert "‹из инструмента›" in result["answer"]
    assert result["tools_needed"], "должно быть определено, какой инструмент нужен"


# ------------------------------------------------------------------ MCP и схема
def test_mcp_has_the_two_tools_and_closed_schemas():
    """MCP: свой сервер, два инструмента, схемы закрыты additionalProperties."""
    import mcp_server

    tools = mcp_server.mcp._tool_manager._tools
    for name in ("egfr_stage", "search_reference"):
        assert name in tools, f"нет инструмента {name}"
        assert tools[name].parameters.get("additionalProperties") is False, (
            f"схема {name} не закрыта"
        )
    assert len(mcp_server.CLOSED_SCHEMAS) == len(tools), "закрыты должны быть все схемы"


def test_egfr_stage_matches_table():
    """Таблицу стадий считает код, а не модель."""
    assert reference.egfr_stage(95)["stage"] == "G1"
    assert reference.egfr_stage(72)["stage"] == "G2"
    assert reference.egfr_stage(52)["stage"] == "G3a"
    stage = reference.egfr_stage(38.5)
    assert stage["stage"] == "G3b"
    assert stage["metformin_half_dose"] is True
    assert stage["metformin_withdraw"] is False
    assert reference.egfr_stage(20)["metformin_withdraw"] is True
    assert reference.egfr_stage(8)["stage"] == "G5"
    with pytest.raises(ValueError):
        reference.egfr_stage(300)


def test_mcp_is_called_over_protocol_not_imported():
    """Хост вызывает инструмент по протоколу: в ответе видно источник mcp:stdio."""
    response = reference.call_mcp("egfr_stage", {"egfr_ml_min": 38.5})
    assert response["ok"] is True, response.get("error")
    assert response["source"] == "mcp:stdio"
    assert response["result"]["stage"] == "G3b"


def test_harness_calls_mcp_tools_and_records_source():
    """Harness вызывает MCP-инструменты и пишет результат в строку трассы."""
    import agent_harness

    run = agent_harness.run_plan(
        "reference-mcp",
        [
            {"tool": "search_reference", "arguments": {"question": "метформин доза", "threshold": 0.3}},
            {"tool": "egfr_stage", "arguments": {"egfr_ml_min": 38.5}},
        ],
    )
    assert run.stop_reason == "answered"
    line = json.loads(run.to_jsonl().splitlines()[1])
    assert line["result"]["source"] == "mcp:stdio"
    assert line["result"]["data"]["stage"] == "G3b"


# ------------------------------------------------------------------ harness
def test_trace_line_has_required_fields():
    """Трасса JSONL: шаг, инструмент, аргументы, результат, причина остановки."""
    import agent_harness

    run = agent_harness.run_plan("reference-trace", agent_harness.CONSILIUM_PLAN)
    lines = [json.loads(line) for line in run.to_jsonl().splitlines()]
    assert lines
    for line in lines:
        for key in ("step", "tool", "arguments", "result", "stop_reason", "status"):
            assert key in line, f"в трассе нет поля {key}"
    assert lines[-1]["stop_reason"] == run.stop_reason, "причина остановки пишется в последнюю строку"


def test_unknown_tool_is_denied():
    """Неизвестный инструмент отклоняется, а не выполняется."""
    import agent_harness

    run = agent_harness.run_plan("reference-unknown", [{"tool": "drop_database", "arguments": {}}])
    assert run.stop_reason == "denied"
    assert "не зарегистрирован" in run.steps[0].note


def test_read_hook_runs_for_every_read_tool():
    """Хук после каждого чтения: заметка «ПДн не найдены» у всех read-инструментов."""
    import agent_harness

    run = agent_harness.run_plan("reference-hook", agent_harness.CONSILIUM_PLAN)
    read_steps = [s for s in run.steps if agent_harness.REGISTRY[s.tool].side_effect == "read"]
    assert read_steps, "в плане должны быть шаги чтения"
    for step in read_steps:
        assert step.note, f"у шага {step.tool} нет заметки хука"


def test_policy_permissions_come_from_file():
    """Права allow/ask/deny читаются из файла, а не зашиты в код."""
    import agent_harness

    assert agent_harness.decision_for("egfr_stage") == "allow"
    assert agent_harness.decision_for("chart_write") == "ask"
    assert agent_harness.policy_problems() == [], "политика и реестр не должны расходиться"


def test_ask_stops_without_signature():
    """ask останавливает цикл: без подписи запись не выполняется."""
    import agent_harness

    run = agent_harness.run_plan(
        "reference-ask",
        [{"tool": "chart_write", "arguments": {"patient_id": "P-0042", "field": "open_questions", "value": "x"}}],
    )
    assert run.stop_reason == "awaiting_doctor"
    assert run.chart_written is False


# ------------------------------------------------------------------ скиллы
def test_skills_pass_spec_validation():
    """Скиллы: SKILL.md по спецификации, раздел «Нельзя» у каждого, scripts/ есть."""
    skills_ref = pytest.importorskip("skills_ref")
    skills_dir = ROOT / "governance" / "skills"
    checked = 0
    for directory in sorted(skills_dir.iterdir()):
        if not directory.is_dir() or not (directory / "SKILL.md").is_file():
            continue
        assert skills_ref.validate(directory) == [], f"{directory.name}: не проходит validate"
        text = (directory / "SKILL.md").read_text(encoding="utf-8")
        assert "## Нельзя" in text, f"{directory.name}: нет раздела «Нельзя»"
        assert "name:" in text and "description:" in text
        assert (directory / "scripts"), f"{directory.name}: нет каталога scripts"
        checked += 1
    assert checked >= 2, "нужно не меньше двух скиллов"


def test_skill_script_runs_only_from_own_directory():
    """run_script запускает скрипт только из scripts/ своего скилла.

    Наружу путь к скрипту не выставляется вовсе: имя скилла проверяется по
    белому списку каталогов, поэтому «../../etc» отклоняется до чтения файла.
    """
    import skill_registry

    with pytest.raises(skill_registry.SkillNotFound):
        skill_registry._skill_dir("../../../etc")
    with pytest.raises(skill_registry.SkillNotFound):
        skill_registry._skill_dir("unknown-skill")

    script = skill_registry._script_path("evidence-check")
    assert script.parent.name == "scripts", "скрипт берётся только из scripts/ своего скилла"
    assert script.parent.parent.name == "evidence-check"

    result = skill_registry.run_skill(
        "query-builder", {"question": "какая доза метформина при СКФ"}
    )
    assert isinstance(result, dict) and result, "скилл должен вернуть разбор"


# ------------------------------------------------------------------ демо и UI
def test_demo_scenario_covers_every_case():
    """Демонстрация: каждый инструмент вызван, обе остановки и отказ видны."""
    scenario = reference.demo_scenario()
    assert 5 <= len(scenario) <= 7, "проверка на 5–7 вопросах"

    outcomes = []
    tools: set[str] = set()
    for item in scenario:
        result = reference.answer(item["question"], path=DB)
        outcomes.append(result["status"])
        tools |= {step["tool"] for step in result["trace"]}

    assert "answered" in outcomes
    assert "refused" in outcomes
    assert "stopped" in outcomes
    for tool in ("find_alarm", "find_out_of_scope", "find_missing_topic", "search", "check_citations"):
        assert tool in tools, f"в демонстрации не вызван шаг {tool}"


def test_app_page_renders_answer_stop_and_refusal():
    """Интерфейс: ответ, остановка и отказ видны на экране, без исключений."""
    streamlit = pytest.importorskip("streamlit.testing.v1")

    def ask(question: str):
        app = streamlit.AppTest.from_file(str(ROOT / "Лекция_3" / "reference_app.py"), default_timeout=180)
        app.run()
        assert not app.exception, app.exception[0].value if app.exception else ""
        app.chat_input[0].set_value(question).run()
        assert not app.exception, app.exception[0].value if app.exception else ""
        return app

    answered = ask("какая доза метформина при снижении скорости клубочковой фильтрации")
    assert len(answered.chat_message) == 2
    assert any("kr:dm2-2024" in m.value for m in answered.caption) or any(
        "kr:dm2-2024" in m.value for m in answered.markdown
    ), "на экране должен быть id фрагмента"

    stopped = ask("у пациента боль в груди")
    assert stopped.error, "остановка должна быть видна как ошибка с причиной"
    assert "тревожный признак" in stopped.error[0].value

    refused = ask("можно ли принимать метформин вместе с алкоголем")
    assert refused.warning, "отказ должен быть виден"
    assert "нет в базе" in refused.warning[0].value.lower()


def test_ui_exposes_similarity_threshold():
    """Настройка порога сходства выведена в интерфейс."""
    streamlit = pytest.importorskip("streamlit.testing.v1")
    app = streamlit.AppTest.from_file(str(ROOT / "Лекция_3" / "reference_app.py"), default_timeout=180).run()
    labels = [slider.label for slider in app.slider]
    assert any("Порог сходства" in label for label in labels), labels
