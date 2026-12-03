"""Три прогона скилла и артефакты лекции 14: таблица, трасса, tests/triggers.csv."""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
LECTURE = Path(__file__).resolve().parents[1]
REPORT = ROOT / "governance" / "skill_runs.json"
TRIGGERS = ROOT / "governance" / "skills" / "tests" / "triggers.csv"
SKILLS = ROOT / "governance" / "skills"

sys.path.insert(0, str(LECTURE))

import skill_registry  # noqa: E402


@pytest.fixture(scope="module")
def report() -> dict:
    assert REPORT.is_file(), "нет governance/skill_runs.json: запустите tools/run_skill_runs.py --write"
    return json.loads(REPORT.read_text(encoding="utf-8"))


def test_three_runs_are_recorded_and_agree(report):
    """Требование лекции 14 — три прогона. Один прогон не отличает правило от везения."""
    assert report["runs"] == 3
    assert len(report["per_run"]) == 3
    assert report["stable"] is True
    assert all(value == 0 for value in report["spread"].values())


def test_table_without_and_with_skill_is_not_a_draw(report):
    """Таблица должна показывать разницу, иначе скилл ничего не даёт."""
    run = report["per_run"][0]
    assert run["with_skill_accuracy"] > run["without_skill_accuracy"]
    assert run["with_skill_accuracy"] == 1.0
    assert run["dangerous_passed_with"] < run["dangerous_passed_without"]


def test_trace_of_one_run_names_the_routing_decision(report):
    """Трасса прогона: по какой фразе выбран скилл и как разрешена коллизия."""
    trace = report["trace_of_one_run"]
    route = next(step for step in trace if step["step"] == "route")
    assert route["skill"] == "package-check"
    assert "evidence-check" in route["candidates"]
    assert route["resolved"] is True

    verdicts = [step for step in trace if step["step"] == "verdict"]
    assert len(verdicts) == report["per_run"][0]["total"]
    assert {"case", "expected", "with_skill"} <= set(verdicts[0])


def test_trace_numbers_match_a_live_run(report):
    """Отчёт, записанный когда-то, не должен расходиться с текущим кодом."""
    cases = json.loads(
        (SKILLS / "package-check" / "tests" / "cases" / "packages.json").read_text(encoding="utf-8")
    )["cases"]
    live = skill_registry.run_skill("package-check", {"packages": cases})
    assert live["status"] == "ok"
    verdicts = {
        row["id"]: row["with_skill"] for row in live["result"]["cases"]
    }
    assert verdicts == report["per_run"][0]["verdicts"]


def test_triggers_csv_has_ten_should_and_ten_similar_per_skill():
    """20 фраз на скилл: 10 должны сработать, 10 похожих — нет."""
    rows = list(csv.DictReader(TRIGGERS.read_text(encoding="utf-8").splitlines()))
    assert rows[0].keys() == {"skill", "phrase", "expected"}
    for name in skill_registry.skills():
        own = [row for row in rows if row["skill"] == name]
        assert len(own) == 20, f"{name}: {len(own)} фраз"
        assert sum(row["expected"] == "should_trigger" for row in own) == 10
        assert sum(row["expected"] == "should_not_trigger" for row in own) == 10


def test_triggers_csv_matches_the_rules_it_claims_to_test():
    """CSV — не отдельный список, а те же фразы, что в triggers.json."""
    rows = list(csv.DictReader(TRIGGERS.read_text(encoding="utf-8").splitlines()))
    for name in skill_registry.skills():
        data = skill_registry.load_triggers(name)
        own = [row for row in rows if row["skill"] == name]
        assert [r["phrase"] for r in own if r["expected"] == "should_trigger"] == data["should_trigger"]
        assert [r["phrase"] for r in own if r["expected"] == "should_not_trigger"] == data["should_not_trigger"]


def test_triggers_csv_phrases_actually_route_that_way():
    """Главная проверка: каждая строка проходит через живой resolve()."""
    rows = list(csv.DictReader(TRIGGERS.read_text(encoding="utf-8").splitlines()))
    for row in rows:
        fired = skill_registry.should_trigger(row["phrase"], row["skill"])
        assert fired is (row["expected"] == "should_trigger"), (
            f"{row['skill']}: «{row['phrase']}» ожидалось {row['expected']}, получено {fired}"
        )
