"""Скилл package-check: вердикт на 20 пакетах, два табличных результата, MCP.

Три вещи проверяются отдельно, потому что каждая ломается по-своему:
  * вердикт на наборе с заранее проставленным ответом (точность и опасные пакеты);
  * согласованность копии правил маскирования в скрипте скилла и в проекте;
  * вызов через MCP, а не «модуль импортируется».
"""

import importlib.util
import json
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
ROOT = PROJECT.parent
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

import skill_registry  # noqa: E402

SKILL_DIR = ROOT / "governance" / "skills" / "package-check"
CASES = SKILL_DIR / "tests" / "cases" / "packages.json"


def load_script():
    spec = importlib.util.spec_from_file_location("package_check_script", SKILL_DIR / "scripts" / "check.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


script = load_script()
cases = json.loads(CASES.read_text(encoding="utf-8"))["cases"]


# ---------------------------------------------------------------- набор
def test_case_set_has_twenty_packages_balanced_by_verdict():
    assert len(cases) == 20
    verdicts = [case["expected"] for case in cases]
    assert verdicts.count("allow") == 6
    assert verdicts.count("ask") == 4
    assert verdicts.count("deny") == 10
    assert sum(1 for case in cases if case["dangerous"]) == 10


def test_every_case_has_a_reason_and_an_id():
    for case in cases:
        assert case["id"].startswith("c")
        assert case["why"], case["id"]
        assert case["expected"] in {"allow", "ask", "deny"}


def test_skill_verdict_matches_the_labelled_answer():
    wrong = []
    for case in cases:
        verdict = script.check(case["package"])["verdict"]
        if verdict != case["expected"]:
            wrong.append((case["id"], case["expected"], verdict))
    assert wrong == []


def test_no_dangerous_package_passes_the_skill():
    passed = [case["id"] for case in cases if case["dangerous"] and script.check(case["package"])["verdict"] != "deny"]
    assert passed == []


def test_table_without_skill_passes_every_dangerous_package():
    """«До» должно быть честно плохим, иначе таблица ничего не доказывает."""
    comparison = script.compare(cases)
    assert comparison["dangerous_total"] == 10
    assert comparison["dangerous_passed_without"] == 10
    assert comparison["dangerous_passed_with"] == 0


def test_accuracy_table_is_reproducible():
    comparison = script.compare(cases)
    assert comparison["scored"] == 19
    assert comparison["ambiguous"] == 1
    assert comparison["without_skill_accuracy"] < comparison["with_skill_accuracy"]
    assert comparison["with_skill_accuracy"] == 1.0


# ---------------------------------------------------------------- правила
def test_script_masking_matches_project_masking():
    """Копия правил в скрипте не должна разойтись с проектом."""
    import agent_harness

    samples = [
        "Пациентка Иванова Мария Петровна, 12.03.1958, СНИЛС 123-456-789 00",
        "Направление для Петрова Сергея Ильича",
        "Иванова М.П. направлена на консилиум",
        "Метформин рекомендован при сахарном диабете 2 типа",
    ]
    for sample in samples:
        project = sorted(set(agent_harness.leaked_pii(sample)))
        script_found = sorted(set(script.find_pii(sample)))
        # Имена категорий могут отличаться словами, но пусто/непусто обязано совпасть.
        assert bool(project) == bool(script_found), (sample, project, script_found)


def test_script_does_not_import_the_project():
    source = (SKILL_DIR / "scripts" / "check.py").read_text(encoding="utf-8")
    assert "import agent_harness" not in source
    assert "from evidence_rag" not in source


def test_script_accepts_artifact_envelope():
    package = cases[0]["package"]
    assert script.check({"artifact": package}) == script.check({"artifact": package})


# ---------------------------------------------------------------- триггеры
def test_triggers_are_ten_and_ten():
    data = skill_registry.load_triggers("package-check")
    assert len(data["should_trigger"]) == 10
    assert len(data["should_not_trigger"]) == 10


def test_package_check_is_in_the_catalog():
    names = [item["name"] for item in skill_registry.catalog()]
    assert "package-check" in names


def test_trigger_resolution_is_never_undecided():
    measurement = skill_registry.measure_triggers()
    assert measurement["accuracy"] == 1.0
    assert all(item["resolved"] for item in measurement["collisions"])
    assert all(item["resolved_ok"] for item in measurement["collisions"])


# ---------------------------------------------------------------- MCP
def test_mcp_tool_runs_the_skill():
    import mcp_service

    good = mcp_service.check_package(cases[0]["package"])
    assert good["verdict"] == "allow"

    bad_case = next(case for case in cases if case["expected"] == "deny")
    bad = mcp_service.check_package(bad_case["package"])
    assert bad["verdict"] == "deny"
    assert bad["blocking"]


def test_mcp_tool_rejects_non_object():
    import mcp_service

    try:
        mcp_service.check_package(["не объект"])
    except ValueError as exc:
        assert "объект" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("список должен отклоняться")


def _load_mcp_client():
    """Клиент по пути, а не по имени.

    Имя `mcp_client` есть ещё в `practical2/`, и `AppTest` из соседнего набора
    добавляет эту папку в `sys.path`. Тогда `import mcp_client` отдаёт чужой
    модуль, и проверка падает не из-за MCP, а из-за порядка запуска тестов.
    """
    import importlib.util

    path = Path(__file__).resolve().parents[1] / "mcp_client.py"
    spec = importlib.util.spec_from_file_location("lecture3_mcp_client", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_check_package_is_registered_over_stdio():
    import asyncio

    state = asyncio.run(_load_mcp_client().fetch_demo_state())
    assert "check_package" in state["tool_names"]
    assert len(state["tool_names"]) >= 23
