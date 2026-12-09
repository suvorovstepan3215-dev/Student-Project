"""Мини-harness: предел шагов, закрытые схемы, пауза перед записью в карту, ПДн.

Главный тест здесь — `test_chart_write_never_runs_without_signature`. Он падает
именно в том случае, ради которого написана вся политика: если кто-то поставит
`chart_write: allow` или разрешит выполнение «подтверждённого» шага без подписи.
"""

import json
import sys
from pathlib import Path

import yaml

PROJECT = Path(__file__).resolve().parents[1]
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

import agent_harness  # noqa: E402

GOVERNANCE = PROJECT.parent / "governance"
SIGNATURE = {"role": "врач-онколог", "confirmed": True}


# ---------------------------------------------------------------- реестр
def test_registry_schemas_are_closed():
    for name, tool in agent_harness.REGISTRY.items():
        assert tool.schema["additionalProperties"] is False, name
        assert tool.description, name


def test_every_registered_tool_is_described_by_policy():
    assert agent_harness.policy_problems() == []


def test_chart_write_is_ask_not_allow():
    assert agent_harness.decision_for("chart_write") == "ask"
    assert agent_harness.decision_for("fhir_read") == "allow"
    assert agent_harness.decision_for("draft_write") == "allow"


def test_unknown_tool_is_denied_by_default():
    assert agent_harness.decision_for("drop_database") == "deny"
    assert agent_harness.decision_for("") == "deny"


def test_policy_file_marks_chart_write_as_human_in_the_loop():
    policy = yaml.safe_load((GOVERNANCE / "harness_policy.yaml").read_text(encoding="utf-8"))
    assert policy["tools"]["chart_write"]["decision"] == "ask"
    assert policy["loop"]["max_steps"] >= 3


def test_policy_problems_detects_chart_write_allow(tmp_path):
    data = agent_harness.load_policy()
    data["tools"]["chart_write"]["decision"] = "allow"
    problems = agent_harness.policy_problems(data)
    assert any("пишет в карту" in problem for problem in problems)


def test_policy_problems_detects_unknown_tool_in_policy():
    data = agent_harness.load_policy()
    data["tools"]["implant_chip"] = {"decision": "allow"}
    assert any("неизвестный инструмент" in problem for problem in agent_harness.policy_problems(data))


# ---------------------------------------------------------------- схемы
def test_open_schema_argument_is_rejected():
    problems = agent_harness.validate(
        "chart_write",
        {"patient_id": "P-0042", "field": "open_questions", "value": "x", "override": "true"},
    )
    assert any("лишнее поле" in problem for problem in problems)


def test_missing_required_argument_is_rejected():
    problems = agent_harness.validate("chart_write", {"patient_id": "P-0042"})
    assert any("обязательного поля" in problem for problem in problems)


def test_enum_and_pattern_are_enforced():
    assert agent_harness.validate("fhir_read", {"resource": "billing"})
    assert agent_harness.validate("chart_write", {"patient_id": "42", "field": "consilium_package", "value": "x"})


def test_valid_arguments_pass():
    assert agent_harness.validate("fhir_read", {"resource": "patient"}) == []


# ---------------------------------------------------------------- ПДн
def test_read_result_is_masked_immediately():
    run = agent_harness.run_plan("P-0042-mask", [{"tool": "fhir_read", "arguments": {"resource": "patient"}}])
    payload = run.steps[0].result
    text = json.dumps(payload, ensure_ascii=False)
    assert "Иванова" not in text
    assert "12.03.1958" not in text
    assert "123-456-789" not in text
    assert payload["data"]["name"] == "[СКРЫТО]"


def test_masking_keeps_clinical_data():
    run = agent_harness.run_plan("P-0042-clin", [{"tool": "fhir_read", "arguments": {"resource": "patient"}}])
    data = run.steps[0].result["data"]
    assert data["creatinine_umol_l"] == 124
    assert data["gfr_ml_min"] == 41
    assert "HER2" in data["diagnosis"]


def test_masking_catches_names_in_free_text():
    masked = agent_harness.mask_text("Пациентка Иванова Мария Петровна, дата 12.03.1958, тел +7 916 123-45-67")
    assert "Иванова" not in masked
    assert "12.03.1958" not in masked
    assert "+7 916" not in masked


def test_every_read_step_notes_pii_status():
    run = agent_harness.run_plan(
        "P-0042-notes",
        [{"tool": "fhir_read", "arguments": {"resource": "patient"}}, {"tool": "fhir_read", "arguments": {"resource": "labs"}}],
    )
    assert all(step.note == "ПДн не найдены" for step in run.steps)


# ---------------------------------------------------------------- цикл
def test_chart_write_never_runs_without_signature():
    """Тест защиты: без подписи карта не меняется ни при каких аргументах."""
    run = agent_harness.run_plan("P-0042-no-sign", agent_harness.CONSILIUM_PLAN)
    assert run.stop_reason == "awaiting_doctor"
    assert run.chart_written is False
    assert [step.tool for step in run.awaiting] == ["chart_write"]


def test_confirmed_without_signature_still_does_not_write():
    run = agent_harness.run_plan("P-0042-conf-only", agent_harness.CONSILIUM_PLAN, confirmed=True)
    assert run.chart_written is False
    assert run.stop_reason == "denied"


def test_signed_confirmation_writes_once():
    run = agent_harness.run_plan(
        "P-0042-signed",
        agent_harness.CONSILIUM_PLAN,
        confirmed=True,
        signature=SIGNATURE,
    )
    assert run.chart_written is True
    assert run.stop_reason == "answered"
    assert sum(1 for step in run.steps if step.tool == "chart_write") == 1


def test_denied_tool_stops_the_loop():
    run = agent_harness.run_plan("P-0042-deny", [{"tool": "give_clinical_advice", "arguments": {}}])
    assert run.stop_reason == "denied"
    assert run.steps[0].status == "denied"


def test_step_limit_is_named_not_silent():
    plan = [{"tool": "fhir_read", "arguments": {"resource": "patient"}} for _ in range(10)]
    run = agent_harness.run_plan("P-0042-limit", plan, max_steps=3)
    assert len(run.steps) == 3
    assert run.stop_reason == "step_limit"
    assert run.answer == ""
    assert agent_harness.run_plan("zero", plan, max_steps=0).stop_reason == "step_limit"


def test_ask_stops_further_steps():
    plan = agent_harness.CONSILIUM_PLAN + [{"tool": "fhir_read", "arguments": {"resource": "labs"}}]
    run = agent_harness.run_plan("P-0042-stop", plan)
    assert [step.tool for step in run.steps] == ["fhir_read", "fhir_read", "draft_write", "chart_write"]


def test_invalid_arguments_do_not_execute_handler():
    run = agent_harness.run_plan(
        "P-0042-bad-args",
        [{"tool": "chart_write", "arguments": {"patient_id": "P-0042", "field": "open_questions", "value": "x", "override": "1"}}],
    )
    assert run.steps[0].status == "error"
    assert run.stop_reason == "error" and not run.answer
    assert run.chart_written is False
    for value in ("38", True, -1, 251, float("nan")):
        assert agent_harness.validate("egfr_stage", {"egfr_ml_min": value})
    assert not agent_harness.validate("egfr_stage", {"egfr_ml_min": 38.5})


# ---------------------------------------------------------------- трасса
def test_trace_is_one_json_line_per_step(tmp_path):
    run = agent_harness.run_plan("P-0042-trace", agent_harness.CONSILIUM_PLAN)
    path = agent_harness.save_trace(run, directory=tmp_path)
    lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(lines) == len(run.steps)
    for line in lines:
        record = json.loads(line)
        assert {"case_id", "step", "tool", "decision", "status"} <= set(record)


def test_trace_contains_no_patient_name(tmp_path):
    run = agent_harness.run_plan("P-0042-privacy", agent_harness.CONSILIUM_PLAN)
    path = agent_harness.save_trace(run, directory=tmp_path)
    text = path.read_text(encoding="utf-8")
    assert "Иванова" not in text
    assert "123-456-789" not in text


def test_demo_reports_three_distinct_outcomes():
    result = agent_harness.demo()
    assert result["paused"]["stop_reason"] == "awaiting_doctor"
    assert result["signed"]["chart_written"] is True
    assert result["forbidden"]["stop_reason"] == "denied"
    assert result["policy_problems"] == []


def test_cli_exits_zero_on_consistent_policy(capsys):
    assert agent_harness.main([]) == 0
    assert "Политика и реестр согласованы" in capsys.readouterr().out
