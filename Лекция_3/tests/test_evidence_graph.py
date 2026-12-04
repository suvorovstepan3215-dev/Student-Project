import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))

import evidence_graph_component  # noqa: E402
from evidence_graph import build_demo_evidence_graph, build_evidence_graph  # noqa: E402


def test_graph_builds_source_grounded_entity_types_and_relations():
    paper = {
        "pmid": "123456",
        "doi": "10.1000/example",
        "title": "A clinical study",
        "url": "https://pubmed.ncbi.nlm.nih.gov/123456/",
        "abstract": "Short abstract from the source.",
        "authors_list": ["Ada Example", "Alex Researcher"],
        "published": "2024-04-01",
        "venue": "Example Journal",
    }
    trial_one = {
        "trial_id": "NCT01234567",
        "title": "Trial one",
        "study_status": "COMPLETED",
        "study_phases": "PHASE2",
        "conditions_list": ["Asthma"],
        "interventions_list": [{"name": "Medicine X", "type": "DRUG"}],
        "url": "https://clinicaltrials.gov/study/NCT01234567",
        "has_results": True,
        "enrollment_count": 120,
        "outcome_measures": [{
            "type": "PRIMARY",
            "title": "Change in glycated hemoglobin",
            "time_frame": "Week 24",
            "description": "Change from baseline.",
            "analyses": ["Difference: -0.4; 95% CI: -0.6 to -0.2"],
            "measurements": ["Treatment: -0.5; Control: -0.1"],
        }],
    }
    trial_two = {
        "trial_id": "NCT07654321",
        "title": "Trial two",
        "conditions_list": ["asthma"],
        "interventions_list": [{"name": "Medicine X", "type": "DRUG"}],
    }
    radar = SimpleNamespace(
        query_terms=["asthma"],
        trials=[
            SimpleNamespace(trial=trial_one, publications=[paper]),
            SimpleNamespace(trial=trial_two, publications=[dict(paper)]),
        ],
    )

    graph = build_evidence_graph(radar)
    nodes = {node["id"]: node for node in graph["nodes"]}
    links = graph["links"]

    assert graph["meta"]["trial_count"] == 2
    assert graph["meta"]["paper_count"] == 1
    assert graph["meta"]["query_term_colors"] == {"asthma": "#1565C0"}
    trial_node = nodes["trial:NCT01234567"]
    trial_details = {item["label"]: item["value"] for item in trial_node["details"]}
    assert trial_details["Статус"] == "Завершено"
    assert trial_details["Фаза"] == "Фаза 2"
    assert sum(node["type"] == "condition" for node in nodes.values()) == 1
    intervention_node = next(node for node in nodes.values() if node["type"] == "intervention")
    intervention_details = {item["label"]: item["value"] for item in intervention_node["details"]}
    assert intervention_details["Тип"] == "Лекарственный препарат"
    paper_node = next(node for node in nodes.values() if node["type"] == "paper")
    assert paper_node["url"] == "https://pubmed.ncbi.nlm.nih.gov/123456/"
    authors = [node for node in nodes.values() if node["type"] == "author"]
    assert len(authors) == 2
    assert all("не сопоставлялась" in node["identity_note"] for node in authors)
    assert sum(edge["type"] == "trial_publication" for edge in links) == 2
    assert sum(edge["type"] == "author_name_unmatched" for edge in links) == 2
    assert all(edge["source"] in nodes and edge["target"] in nodes for edge in links)
    assert all(edge["relation_basis"] for edge in links)
    assert all("strength" not in edge for edge in links)
    assert {edge["type"] for edge in links} >= {"trial_publication", "registered_condition", "registered_intervention"}
    assert graph["meta"]["matched_trial_count"] == 2
    assert graph["meta"]["outcome_count"] == 1
    assert nodes["trial:NCT01234567"]["query_terms"] == ["asthma"]
    outcome_node = next(node for node in nodes.values() if node["type"] == "outcome")
    outcome_details = {item["label"]: item["value"] for item in outcome_node["details"]}
    assert outcome_details["Срок измерения"] == "Week 24"
    assert "95% CI" in outcome_details["Анализы и статистики, как сообщены в реестре"]
    assert all(node.get("query_terms") == ["asthma"] for node in nodes.values())


def test_common_condition_aliases_share_one_node_and_preserve_source_spellings():
    trials = [
        SimpleNamespace(
            trial={"trial_id": "NCT00000011", "title": "One", "conditions_list": ["Type 2 diabetes"]},
            publications=[],
        ),
        SimpleNamespace(
            trial={"trial_id": "NCT00000012", "title": "Two", "conditions_list": ["Diabetes Mellitus, Type 2"]},
            publications=[],
        ),
    ]

    graph = build_evidence_graph(SimpleNamespace(query_terms=[], trials=trials))
    condition_nodes = [node for node in graph["nodes"] if node["type"] == "condition"]

    assert len(condition_nodes) == 1
    assert condition_nodes[0]["label"] == "Type 2 diabetes mellitus"
    aliases = next(item["value"] for item in condition_nodes[0]["details"] if item["label"] == "Объединённые исходные обозначения")
    assert "Type 2 diabetes" in aliases and "Diabetes Mellitus, Type 2" in aliases


def test_graph_rejects_non_nct_trials_and_respects_publication_cap():
    trials = [
        SimpleNamespace(
            trial={"trial_id": identifier, "title": identifier},
            publications=[{"pmid": str(index + 1), "title": f"Paper {index}"}],
        )
        for index, identifier in enumerate(["not-an-id", "NCT00000001", "NCT00000002"])
    ]
    graph = build_evidence_graph(SimpleNamespace(trials=trials), max_papers=1)
    types = [node["type"] for node in graph["nodes"]]

    assert graph["meta"]["trial_count"] == 2
    assert graph["meta"]["paper_count"] == 1
    assert types.count("trial") == 2
    assert types.count("paper") == 1
    assert all(not node["id"].endswith("not-an-id") for node in graph["nodes"])


def test_graph_supports_one_thousand_trial_records():
    trials = [
        SimpleNamespace(
            trial={"trial_id": f"NCT{index:08d}", "title": f"Trial {index}"},
            publications=[],
        )
        for index in range(1, 1001)
    ]
    graph = build_evidence_graph(SimpleNamespace(trials=trials))
    assert graph["meta"]["trial_count"] == 1000
    assert sum(node["type"] == "trial" for node in graph["nodes"]) == 1000


def test_graph_can_render_hundreds_of_nodes_and_enforces_explicit_node_limit():
    trials = [
        SimpleNamespace(
            trial={
                "trial_id": f"NCT{index:08d}",
                "title": f"Trial {index}",
                "conditions_list": [f"Condition {index}-{item}" for item in range(8)],
            },
            publications=[],
        )
        for index in range(1, 101)
    ]
    radar = SimpleNamespace(trials=trials)

    large_graph = build_evidence_graph(radar, max_nodes=1000)
    assert large_graph["meta"]["node_count"] == 900
    assert large_graph["meta"]["max_nodes"] == 1000
    assert not large_graph["meta"]["node_limit_reached"]

    capped_graph = build_evidence_graph(radar, max_nodes=120)
    assert capped_graph["meta"]["node_count"] == 120
    assert capped_graph["meta"]["node_limit_reached"]
    assert all(edge["source"] in {node["id"] for node in capped_graph["nodes"]} for edge in capped_graph["links"])
    assert all(edge["target"] in {node["id"] for node in capped_graph["nodes"]} for edge in capped_graph["links"])


def test_demo_graph_is_populated_and_unambiguously_marked_as_synthetic():
    graph = build_demo_evidence_graph()
    assert len(graph["nodes"]) == 6
    assert len(graph["links"]) == 5
    assert {node["type"] for node in graph["nodes"]} == {
        "trial",
        "paper",
        "author",
        "intervention",
        "condition",
        "outcome",
    }
    assert all("Демонстрационные данные" in str(node) for node in graph["nodes"])
    assert not any(node.get("url") for node in graph["nodes"])


def test_graph_is_served_as_small_shell_with_separate_data_and_bundle(monkeypatch):
    """Граф отдаётся оболочкой на пару килобайт, а не бандлом внутри iframe.

    Раньше тест требовал, чтобы данные и весь JavaScript были вставлены в одну
    строку `components.html`. Это устройство и было причиной белых вспышек:
    76 КБ пересобирались на каждый клик. Теперь проверяется контракт новой
    схемы — и при этом все элементы интерфейса графа по-прежнему на месте.
    """
    calls = {}
    monkeypatch.setattr(
        evidence_graph_component.st,
        "iframe",
        lambda src, **kwargs: calls.update(src=src, **kwargs),
    )
    data = build_demo_evidence_graph()

    evidence_graph_component.evidence_graph(data, height=760)

    src = calls["src"]
    assert "/app/static/evidence_graph/shell.html" in src
    assert "data=data-" in src
    # Данные лежат отдельным файлом и совпадают с переданными.
    name = src.split("data=", 1)[1].split("&", 1)[0]
    stored = evidence_graph_component.ASSET_DIR / evidence_graph_component.DATA_SUBDIR / name
    assert json.loads(stored.read_text(encoding="utf-8")) == data

    # Бандл и оболочка — отдельные файлы, содержимое не склеено в URL.
    shell = (evidence_graph_component.ASSET_DIR / evidence_graph_component.SHELL_NAME).read_text(encoding="utf-8")
    bundle = (evidence_graph_component.ASSET_DIR / evidence_graph_component.BUNDLE_NAME).read_text(encoding="utf-8")
    assert "bundle.js" in shell
    assert 'id="graph"' in shell and 'id="graph-wrap"' in shell
    assert '<script src="./evidence_graph_bundle.js"></script>' not in shell
    # Порог поднят с 8 КБ до 24 КБ намеренно: оболочка теперь = разметка
    # шаблона (~15 КБ, без неё бандл не стартует) + загрузчик (~2 КБ). Бандл
    # (58 КБ) по-прежнему НЕ внутри: его тянут отдельным файлом.
    assert len(shell) < 24_000, "оболочка разрослась — похоже, бандл снова вставлен внутрь"
    assert len(shell) < len(bundle), "оболочка не должна быть больше самого бандла"

    # Всё, что нужно интерфейсу графа, живёт в статике, а не пропало.
    static_parts = shell + bundle + (evidence_graph_component.STATIC_DIR / "index.html").read_text(encoding="utf-8")
    for marker in (
        "evidence-graph-node-selected",
        'id="term-filters"',
        'id="type-filters"',
        'id="export-graph"',
        'id="filter-reset"',
        'id="include-unmatched"',
        'id="relation-legend"',
        'id="exit-focus"',
        'id="show-all-graph"',
    ):
        assert marker in static_parts, marker
    assert "Math.max(7,Math.min(28" in static_parts
    assert "?320:" in static_parts
    assert "aria-keyshortcuts" in static_parts and 'w:[0,1]' in static_parts
    assert "reported_outcome" in static_parts
    assert '"d3-force-3d": "3.0.6"' in (PROJECT / "graph_frontend" / "package.json").read_text(encoding="utf-8")
    assert "ForceGraph3D" not in static_parts and "THREE" not in static_parts
    assert calls["height"] == 760
    evidence_graph_component.invalidate()


def test_shell_fetches_bundle_by_relative_url_that_resolves_next_to_it(monkeypatch):
    """Оболочка берёт бандл по адресу, который после склейки с её URL существует.

    Здесь был живой дефект: в оболочке стояло `app/static/evidence_graph/bundle.js`,
    а оболочка сама отдаётся по `/app/static/evidence_graph/shell.html`. Браузер
    склеивает адреса, и запрос уходил на
    `/app/static/evidence_graph/app/static/evidence_graph/bundle.js` — 404 и
    надпись «Не удалось показать карту связей: bundle 404». В тесте не было
    ничего про этот адрес, поэтому поломка прошла проверки: тест смотрел на
    еслиrame и на содержимое файлов, но не на то, куда реально пойдёт fetch.

    Проверяем именно склейку: берём адрес оболочки из `st.iframe`, вытаскиваем
    путь из `fetch(...)` и разрешаем его относительно оболочки — как браузер.
    """
    from urllib.parse import urljoin

    calls = {}
    monkeypatch.setattr(
        evidence_graph_component.st,
        "iframe",
        lambda src, **kwargs: calls.update(src=src, **kwargs),
    )
    evidence_graph_component.evidence_graph(build_demo_evidence_graph())

    shell_src = calls["src"]
    shell_url = f"http://localhost:8501{shell_src}"
    shell_html = (evidence_graph_component.ASSET_DIR / evidence_graph_component.SHELL_NAME).read_text(
        encoding="utf-8"
    )

    # Все адреса из fetch('...') в оболочке.
    fetched = re.findall(r"fetch\('([^']+)'", shell_html)
    assert fetched, "в оболочке не нашлось ни одного fetch — проверять нечего"

    for raw in fetched:
        # Внутри оболочки путь для данных склеивается в рантайме; статическую
        # часть до плюса проверяем отдельно.
        if "' +" in raw or raw.endswith("/"):
            continue
        resolved = urljoin(shell_url, raw).replace("http://localhost:8501", "").split("?")[0]
        expected = f"/app/static/evidence_graph/{raw.split('?')[0]}"
        assert resolved == expected, f"адрес {raw!r} разрешается в {resolved}, а файл лежит в {expected}"
        # Двойного префикса быть не должно — именно он давал 404.
        assert "/app/static/evidence_graph/app/static" not in resolved

    # Каталог данных запрашивается относительно оболочки и лежит внутри него.
    assert "evidence_graph_data/" in shell_html
    assert (evidence_graph_component.ASSET_DIR / evidence_graph_component.DATA_SUBDIR).is_dir()


def test_shell_contains_every_element_the_bundle_looks_for():
    """В оболочке iframe есть вся разметка, на которую рассчитывает бандл.

    Здесь была причина «окошка нет, ошибки нет». Оболочка собиралась с нуля и
    содержала только `#evidence-graph-root`, а бандл — это готовый интерфейс:
    он сразу ищет `#graph`, `#graph-wrap`, `#graph-stats`, `#term-filters`,
    `#type-filters`, `#node-search`, `#node-card`, `#details` и падает на первом
    же обращении к отсутствующему узлу. Ошибка происходила внутри iframe:
    Streamlit её не показывает, а загрузчик уже успевал убрать надпись
    «Загружаем карту связей…». Снаружи это выглядело как пустое место.

    Тест сверяет два списка: что запрашивает бандл и что есть в оболочке.
    """
    shell_html = evidence_graph_component._shell_html(920, bundle_size=12345)
    bundle = (
        evidence_graph_component.STATIC_DIR / "evidence_graph_bundle.js"
    ).read_text(encoding="utf-8")

    wanted = set(re.findall(r'getElementById\("([^"]+)"\)', bundle))
    # Эти два узла бандл создаёт сам — требует их не от шаблона.
    wanted -= {"evidence-graph-fallback", "focus-neighborhood"}
    present = set(re.findall(r'id="([^"]+)"', shell_html))

    missing = sorted(wanted - present)
    assert missing == [], f"бандл ищет элементы, которых нет в оболочке: {missing}"


def test_shell_startup_payload_is_base64_as_bundle_expects():
    """Загрузчик кладёт данные в base64 — ровно в том виде, в каком их ждёт бандл.

    Бандл читает `#evidence-graph-data` через `atob`. Если положить туда сырой
    JSON, разбор падает на первом же не-ASCII символе (а весь текст графа —
    русский), и карта снова не появляется.
    """
    shell_html = evidence_graph_component._shell_html(920, bundle_size=12345)
    bundle = (
        evidence_graph_component.STATIC_DIR / "evidence_graph_bundle.js"
    ).read_text(encoding="utf-8")

    assert "atob(" in bundle, "бандл перестал ждать base64 — проверка устарела"
    assert "btoa(" in shell_html, "загрузчик не кодирует данные в base64"
    assert "JSON.stringify(data)" in shell_html


def test_shell_height_is_taken_from_the_call_not_hardcoded():
    """Высота iframe задаётся снаружи: иначе граф обрезался бы на высоких экранах."""
    short = evidence_graph_component._shell_html(690, bundle_size=1)
    tall = evidence_graph_component._shell_html(920, bundle_size=1)
    assert "min-height: 690px" in short
    assert "min-height: 920px" in tall
