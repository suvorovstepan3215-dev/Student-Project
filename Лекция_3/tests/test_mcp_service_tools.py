"""Инструменты MCP-сервиса: границы аргументов и поведение на краях.

Чем это отличается от тестов интерфейса. Здесь проверяется то, что видит
**внешний агент** — MCP-хост вызывает эти функции по JSON-схеме, и ошибка в
границах превращается не в понятную надпись в интерфейсе, а в мусор в контексте
модели:

* `rows=0` или `rows=100000` не должны доходить до источника: это либо пустой
  ответ, либо чужой трафик;
* выдержка вокруг совпадения нужна, чтобы модель цитировала фрагмент, а не
  весь документ, — но она не должна быть пустой, если совпадения нет;
* неизвестный скилл — ошибка аргумента, а не «пустой результат»: агент обязан
  понять, что позвал не то;
* сбой скрипта скилла — это результат `status=error`, а не исключение
  транспорта: иначе агент примет пустоту за «всё хорошо».

Сети нет: всё либо локальное, либо подменено.
"""

import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
if str(HERE.parent) not in sys.path:
    sys.path.insert(0, str(HERE.parent))

import mcp_service  # noqa: E402


class _Items(list):
    """Список записей с диагностикой — как их возвращает scraper."""

    def diagnostics(self):
        return {"errors": [], "warnings": [], "source_statuses": {"x": "ok"}}


# ------------------------------------------------------------------ каталог
def test_sources_catalog_describes_every_configured_source():
    """Каждый источник в каталоге имеет имя, описание и подсказку по запросу.

    Каталог — это то, что читает агент, чтобы выбрать источник. Источник без
    описания он выбрать не сможет.
    """
    catalog = mcp_service.list_sources_catalog()
    assert catalog["sources"]
    for source in catalog["sources"]:
        assert source["id"]
        assert source["name"]
        assert source["description"]
        assert source["query_hint"]
    ids = [source["id"] for source in catalog["sources"]]
    assert len(ids) == len(set(ids))


def test_sources_catalog_states_its_limits():
    """Каталог называет пределы: число тем, длину темы, строки, длину текста."""
    limits = mcp_service.list_sources_catalog()["limits"]
    assert limits["topics"] > 0
    assert limits["topic_length"] > 0
    assert limits["rows_per_source"] > 0
    assert limits["summary_text_length"] > 0


# ------------------------------------------------------------ поиск по источнику
def test_search_source_rejects_rows_outside_the_bound(monkeypatch):
    """Строк вне диапазона — отказ до обращения к источнику.

    Ноль строк бессмысленен, а тысячи — это чужой трафик от нашего имени.
    Проверяется, что источник даже не вызывается.
    """
    called = []
    monkeypatch.setattr(mcp_service, "fetch_source", lambda *a, **k: called.append(a) or _Items())
    for rows in (0, -1, 101, 10**6):
        with pytest.raises(ValueError):
            mcp_service.search_source("pubmed", ["диабет"], rows=rows)
    assert called == [], "источник не должен вызываться при неверном rows"


def test_search_source_rejects_unknown_source():
    """Неизвестный источник — ошибка, а не пустая выдача."""
    with pytest.raises(ValueError):
        mcp_service.search_source("не-источник", ["диабет"], rows=5)


def test_search_source_returns_resolved_dates_and_count(monkeypatch):
    """Ответ содержит разрешённые даты и число записей — их читает агент."""
    monkeypatch.setattr(
        mcp_service,
        "fetch_source",
        lambda *a, **k: _Items([{"identifier": "pmid:1", "title": "T"}]),
    )
    answer = mcp_service.search_source(
        "pubmed", ["диабет"], rows=5, date_from="2024-01-01", date_to="2024-12-31"
    )
    assert answer["source"] == "pubmed"
    assert answer["date_from"] == "2024-01-01"
    assert answer["date_to"] == "2024-12-31"
    assert answer["count"] == 1
    assert answer["topics"] == ["диабет"]


def test_search_source_rejects_a_malformed_date(monkeypatch):
    """Кривая дата — понятная ошибка, а не тихий переход на сегодня."""
    monkeypatch.setattr(mcp_service, "fetch_source", lambda *a, **k: _Items())
    with pytest.raises(ValueError):
        mcp_service.search_source("pubmed", ["диабет"], rows=5, date_from="31.12.2024")


def test_search_publications_uses_configured_sources_by_default(monkeypatch):
    """Источники по умолчанию берутся из конфига, если не заданы явно."""
    seen = {}

    def fake_items(topics, sources, rows, **kwargs):
        seen["sources"] = sources
        return _Items()

    monkeypatch.setattr(mcp_service, "get_new_items", fake_items)
    monkeypatch.setattr(mcp_service, "load_config", lambda: {"sources": ["pubmed", "arxiv"]})
    mcp_service.search_publications(["диабет"], rows=3)
    assert seen["sources"] == ["pubmed", "arxiv"]


def test_search_publications_does_not_write_history(monkeypatch):
    """Поиск через MCP не пишет историю: инструмент объявлен как read-only.

    Это не удобство, а обещание: чужой агент не должен менять состояние
    пользователя, вызвав поиск.
    """
    captured = {}

    def fake_items(topics, sources, rows, **kwargs):
        captured.update(kwargs)
        return _Items()

    monkeypatch.setattr(mcp_service, "get_new_items", fake_items)
    monkeypatch.setattr(mcp_service, "load_config", lambda: {})
    mcp_service.search_publications(["диабет"], sources=["pubmed"], rows=3)
    assert captured["save_history"] is False
    assert captured["skip_seen"] is False


# --------------------------------------------------------------- выдержки
def test_snippet_is_centred_on_the_match_and_marked():
    """Выдержка строится вокруг совпадения и помечена многоточиями.

    Модели даётся кусок документа, а не весь текст: иначе контекст заполнится
    одним источником. Но кусок должен содержать то, ради чего он взят.
    """
    text = "Пролог. " * 50 + "Здесь сказано про метформин и сердечно-сосудистые исходы. " + "Хвост. " * 50
    snippet = mcp_service._snippet_around(text, ["метформин"], window=120)
    assert "метформин" in snippet
    assert snippet.startswith("…")
    assert snippet.endswith("…")
    assert len(snippet) < len(text)


def test_snippet_without_match_returns_the_beginning():
    """Нет совпадения — начало текста, а не пустая строка.

    Пустая выдержка выглядела бы как «в документе ничего нет».
    """
    text = "Один. Два. Три."
    snippet = mcp_service._snippet_around(text, ["нет-такого"], window=100)
    assert snippet == text


def test_snippet_ignores_empty_terms_and_handles_empty_text():
    """Пустые термины пропускаются, пустой текст даёт пустую выдержку."""
    assert mcp_service._snippet_around("текст", ["", "  "], window=50) == "текст"
    assert mcp_service._snippet_around("", ["текст"], window=50) == ""


def test_snippet_marks_truncation_only_when_truncated():
    """Многоточие в конце — только если текст действительно обрезан."""
    short = "короткий текст"
    assert mcp_service._snippet_around(short, ["нет"], window=100) == short


# -------------------------------------------------------- тексты и препараты
def test_summary_refuses_empty_text():
    """Пустой текст на суммаризацию — ошибка аргумента."""
    for value in ("", "   ", None, 5):
        with pytest.raises(ValueError, match="text"):
            mcp_service.summarize_text(value)


def test_drug_resolution_refuses_empty_name():
    """Пустое название препарата — ошибка, а не «неизвестный препарат»."""
    for value in ("", "  ", None):
        with pytest.raises(ValueError, match="name"):
            mcp_service.resolve_drug_entity(value)


def test_drug_resolution_adds_search_terms_and_dictionary_matches():
    """Ответ содержит термины для поиска и подсказки из словаря."""
    answer = mcp_service.resolve_drug_entity("метформин")
    assert answer["resolved"] is True
    assert answer["search_terms"][0] == "metformin"
    assert answer["dictionary_matches"]


# ------------------------------------------------------------- обход графа
GRAPH = {
    "nodes": [
        {"id": "a", "label": "Метформин"},
        {"id": "b", "label": "Сахарный диабет 2 типа"},
        {"id": "c", "label": "Сердечно-сосудистые исходы"},
        {"id": "d", "label": "Отдельная тема"},
    ],
    "links": [
        {"source": "a", "target": "b"},
        {"source": "b", "target": "c"},
        {"source": "d", "target": "a"},
    ],
}


def test_neighbors_of_a_node_one_step_away():
    """Глубина 1 — только прямые соседи, без второй волны."""
    answer = mcp_service.get_entity_neighbors(GRAPH, node_id="a", depth=1)
    ids = {node["id"] for node in answer["nodes"]}
    assert ids == {"a", "b", "d"}, ids
    assert "c" not in ids
    assert answer["focus_ids"] == ["a"]


def test_neighbors_by_query_find_the_node_by_label():
    """Узел ищется по части подписи, без знания идентификатора."""
    answer = mcp_service.get_entity_neighbors(GRAPH, query="метформин", depth=1)
    assert answer["focus_ids"] == ["a"]
    assert {node["id"] for node in answer["nodes"]} == {"a", "b", "d"}


def test_neighbors_of_two_steps_include_the_second_wave():
    """Глубина 2 добавляет вторую волну — и только её."""
    answer = mcp_service.get_entity_neighbors(GRAPH, node_id="a", depth=2)
    assert {node["id"] for node in answer["nodes"]} == {"a", "b", "c", "d"}


def test_neighbors_keep_only_links_inside_the_subgraph():
    """Рёбра вне выбранных вершин не попадают в ответ.

    Иначе граф ссылался бы на вершины, которых в ответе нет, и клиент падал бы
    при отрисовке.
    """
    answer = mcp_service.get_entity_neighbors(GRAPH, node_id="c", depth=1)
    ids = {node["id"] for node in answer["nodes"]}
    for link in answer["links"]:
        assert link["source"] in ids and link["target"] in ids


def test_missing_focus_returns_a_note_so_the_agent_knows_why():
    """Не найдено — не пустой ответ без объяснения, а ответ с причиной."""
    answer = mcp_service.get_entity_neighbors(GRAPH, node_id="нет-такой", depth=1)
    assert answer["nodes"] == []
    assert answer["links"] == []
    assert "не найдена" in answer["note"]


def test_neighbors_reject_excessive_depth():
    """Глубина ограничена: иначе один вызов вернёт весь граф."""
    with pytest.raises(ValueError):
        mcp_service.get_entity_neighbors(GRAPH, node_id="a", depth=99)


def test_neighbors_tolerate_a_graph_without_links_key():
    """Граф без рёбер — валидный вход, а не падение."""
    answer = mcp_service.get_entity_neighbors({"nodes": [{"id": "a", "label": "A"}]}, node_id="a")
    assert [node["id"] for node in answer["nodes"]] == ["a"]


# --------------------------------------------------------------- скиллы
def test_unknown_skill_is_an_argument_error_listing_available():
    """Неизвестный скилл — ошибка с перечнем доступных.

    Пустой результат агент принял бы за «скилл отработал и ничего не нашёл».
    """
    with pytest.raises(ValueError, match="package-check"):
        mcp_service.run_skill_tool("не-скилл", {})


def test_skill_payload_must_be_an_object():
    """Вход скилла — объект JSON, а не список и не строка."""
    for payload in ([], "строка", None):
        with pytest.raises(ValueError, match="payload"):
            mcp_service.run_skill_tool("package-check", payload)


def test_oversized_skill_payload_is_refused():
    """Слишком большой вход отклоняется: это защита от подмены контекста."""
    huge = {"packages": [{"id": "x" * 1000}] * 100}
    with pytest.raises(ValueError, match="длиннее"):
        mcp_service.run_skill_tool("package-check", huge)
    with pytest.raises(ValueError, match="длиннее"):
        mcp_service.check_package({"packages": [{"id": "x" * 1000}] * 100})


def test_check_package_refuses_non_object():
    """Пакет для проверки — объект; список или строка отклоняются."""
    with pytest.raises(ValueError, match="объектом"):
        mcp_service.check_package(["не объект"])


def test_skill_failure_is_a_result_not_an_exception(monkeypatch):
    """Сбой скрипта скилла возвращается как `status=error`.

    Исключение транспорта агент обработает как «сервер сломан», а не как
    «пакет не проверен». Это разные решения наверху.
    """
    monkeypatch.setattr(
        mcp_service,
        "run_skill_tool",
        lambda name, payload=None: {"skill": name, "status": "error", "error": "упал"},
    )
    verdict = mcp_service.check_package({"packages": []})
    assert verdict["verdict"] == "error"
    assert "упал" in verdict["reason"]
    assert verdict["not_clinical_advice"] is True


def test_check_package_passes_through_the_skill_result(monkeypatch):
    """Вердикт скилла не переписывается: его поля доходят до агента как есть."""
    monkeypatch.setattr(
        mcp_service,
        "run_skill_tool",
        lambda name, payload=None: {"status": "ok", "result": {"verdict": "deny", "reasons": ["нет подписи"]}},
    )
    verdict = mcp_service.check_package({"packages": []})
    assert verdict["verdict"] == "deny"
    assert verdict["reasons"] == ["нет подписи"]


def test_unknown_skill_text_is_a_readable_error():
    """Чтение неизвестного SKILL.md — ошибка с именами доступных скиллов."""
    with pytest.raises(ValueError):
        mcp_service.read_skill_text("нет-такого-скилла")


def test_skills_catalog_has_a_trigger_accuracy():
    """Каталог отдаёт точность срабатывания фраз, а не только список.

    Точность — то, ради чего каталог открыт наружу: агент должен знать, можно
    ли полагаться на выбор скилла по фразе.
    """
    catalog = mcp_service.list_skills_catalog()
    assert catalog["skills"]
    assert catalog["trigger_check"]["phrases"] > 0
    assert 0.0 <= catalog["trigger_check"]["accuracy"] <= 1.0


# ---------------------------------------------------------------- проверка цитат
def test_claim_check_requires_fragments():
    """Без фрагментов проверять нечего — ответ говорит это прямо."""
    for fragments in ([], None, "строка"):
        answer = mcp_service.verify_answer_claims("Утверждение [1].", fragments)
        assert answer["passed"] is False
        assert "фрагментов" in answer["error"]


def test_claim_check_returns_a_gate_verdict():
    """Проверка утверждений возвращает пройден ли шлюз и почему."""
    fragments = [{"rank": 1, "text": "Метформин снижает частоту сердечно-сосудистых событий."}]
    answer = mcp_service.verify_answer_claims(
        "Метформин снижает частоту сердечно-сосудистых событий [1].", fragments
    )
    assert "gate_passed" in answer
    assert isinstance(answer["gate_reasons"], list)
    assert answer["not_clinical_advice"] is True


# --------------------------------------------------------------- оценка поиска
def test_retrieval_evaluation_states_its_provenance():
    """Отчёт оценки помечен как синтетический корпус.

    Иначе число из отчёта можно принять за измерение на реальных данных.
    """
    report = mcp_service.evaluate_retrieval(k=2)
    assert report["provenance"] == "synthetic_labelled_corpus"
    assert report["not_clinical_advice"] is True
    with pytest.raises(ValueError):
        mcp_service.evaluate_retrieval(k=0)
