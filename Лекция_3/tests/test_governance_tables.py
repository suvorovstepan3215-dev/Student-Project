"""Таблицы прав обязаны быть выводом из YAML, а не отдельным документом.

Смысл этих тестов: поймать самый неприятный вид расхождения — когда в
`policy.yaml` одно, в `policy.csv` другое, а на защите показывают CSV.
Поэтому проверяется не «файл есть», а «файл равен пересчёту».
"""

import importlib.util
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

GOVERNANCE = PROJECT.parent / "governance"


def load_graph_module():
    spec = importlib.util.spec_from_file_location("gov_graph_under_test", GOVERNANCE / "graph.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


graph_module = load_graph_module()


def test_generated_files_are_in_sync_with_policy():
    assert graph_module.check_outputs() == []


def test_policy_csv_has_every_agent_action_pair():
    import policy_check

    policy = policy_check.load_policy()
    expected = {
        (agent, action)
        for agent, entry in (policy.get("agents") or {}).items()
        for action in (entry.get("actions") or {})
    }
    rows = graph_module.policy_rows()
    assert {(row["agent"], row["action"]) for row in rows} == expected


def test_policy_csv_marks_human_in_the_loop_and_global_deny():
    rows = {row["action"]: row for row in graph_module.policy_rows() if row["agent"] == "navigator"}
    assert rows["export_report"]["decision"] == "ask"
    assert rows["export_report"]["human_in_the_loop"] == "да"
    assert rows["write_patient_record"]["decision"] == "deny"
    assert rows["write_patient_record"]["global_deny"] == "да"


def test_rule_of_two_csv_leaves_no_third_yes_uncovered():
    rows = graph_module.rule_rows()
    assert rows
    for row in rows:
        if row["over_limit"] == "да":
            assert row["closed_by"].strip(), f"{row['agent']}: третье «да» не закрыто"


def test_graph_is_built_from_policy_not_handwritten():
    graph = graph_module.build_graph()
    agent_ids = {node["id"] for node in graph["nodes"] if node["type"] == "agent"}
    assert "agent:navigator" in agent_ids
    assert "system:limit" in {node["id"] for node in graph["nodes"]}
    actions = {link["target"] for link in graph["links"] if link["target"].startswith("action:")}
    assert "action:export_report" in actions
    # Каждое действие, требующее паузы, соединено с пределом.
    limit_sources = {link["source"] for link in graph["links"] if link["target"] == "system:limit"}
    assert "action:export_report" in limit_sources


def test_graph_has_no_duplicate_nodes():
    graph = graph_module.build_graph()
    ids = [node["id"] for node in graph["nodes"]]
    assert len(ids) == len(set(ids))


def test_check_reports_drift_when_file_is_tampered(tmp_path, monkeypatch):
    """Если файл подменили руками, --check обязан это назвать, а не промолчать."""
    target = tmp_path / "policy.csv"
    target.write_text("agent,action\nnavigator,fake\n", encoding="utf-8")
    monkeypatch.setattr(graph_module, "POLICY_CSV", target)
    problems = graph_module.check_outputs()
    assert any("policy.csv" in problem for problem in problems)


def test_check_reports_missing_file(tmp_path, monkeypatch):
    monkeypatch.setattr(graph_module, "RULE_CSV", tmp_path / "rule_of_two.csv")
    problems = graph_module.check_outputs()
    assert any("файла нет" in problem for problem in problems)


def test_mermaid_contains_every_agent():
    text = graph_module.to_mermaid(graph_module.build_graph())
    for agent in ("navigator", "rag_assistant", "graph_builder"):
        assert agent in text
    assert text.startswith("flowchart")
