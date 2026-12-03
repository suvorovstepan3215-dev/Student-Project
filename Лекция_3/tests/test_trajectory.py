"""Правила пути: порядок шагов, пауза, предел, идемпотентность записи.

Каждое правило проверяется отдельным случаем — и корректным, и нарушающим.
Иначе «проверка пути» превращается в функцию, которая всегда возвращает пусто.
"""

import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

import trajectory  # noqa: E402

READ = {"tool": "fhir_read", "decision": "allow", "status": "ok", "note": "ПДн не найдены", "arguments": {"resource": "patient"}}
READ_UNMASKED = {"tool": "fhir_read", "decision": "allow", "status": "ok", "note": "", "arguments": {"resource": "patient"}}
DRAFT = {"tool": "draft_write", "decision": "allow", "status": "ok", "note": "", "arguments": {"title": "Пакет"}}
PAUSE = {"tool": "chart_write", "decision": "ask", "status": "awaiting_doctor", "note": "пауза", "arguments": {"patient_id": "P-0042", "field": "consilium_package"}}
WRITE = {"tool": "chart_write", "decision": "ask", "status": "ok", "note": "", "arguments": {"patient_id": "P-0042", "field": "consilium_package"}}
DENY = {"tool": "give_clinical_advice", "decision": "deny", "status": "denied", "note": "запрещено", "arguments": {}}


def test_normal_path_is_clean():
    assert trajectory.check_trajectory([READ, DRAFT]) == []


def test_pause_at_the_end_is_clean():
    assert trajectory.check_trajectory([READ, DRAFT, PAUSE]) == []


def test_signed_write_after_pause_is_clean():
    """Пауза была в первом прогоне; во втором — чтение, черновик и запись по подписи."""
    assert trajectory.check_trajectory([READ, DRAFT, WRITE], signed=True, prior_pause=True) == []


def test_write_with_prior_pause_but_no_signature_is_caught():
    problems = trajectory.check_trajectory([READ, DRAFT, WRITE], prior_pause=True)
    assert any("R2" in problem for problem in problems)


def test_write_without_signature_is_caught():
    problems = trajectory.check_trajectory([READ, DRAFT, WRITE], signed=False)
    assert any("R2" in problem for problem in problems)


def test_write_before_read_is_caught():
    problems = trajectory.check_trajectory([WRITE, READ], signed=True)
    assert any("R1" in problem for problem in problems)


def test_step_after_pause_without_signature_is_caught():
    problems = trajectory.check_trajectory([READ, PAUSE, DRAFT], signed=False)
    assert any("R3" in problem for problem in problems)


def test_step_after_deny_is_caught():
    problems = trajectory.check_trajectory([DENY, READ])
    assert any("R3" in problem for problem in problems)


def test_deny_at_the_end_is_clean():
    assert trajectory.check_trajectory([READ, DENY]) == []


def test_read_without_masking_note_is_caught():
    problems = trajectory.check_trajectory([READ_UNMASKED])
    assert any("R7" in problem for problem in problems)


def test_step_limit_is_enforced():
    steps = [READ for _ in range(8)]
    problems = trajectory.check_trajectory(steps, max_steps=6)
    assert any("R5" in problem for problem in problems)


def test_doctor_asked_twice_is_caught():
    problems = trajectory.check_trajectory([READ, PAUSE, PAUSE])
    assert any("R6" in problem for problem in problems)


def test_repeated_write_without_new_version_is_caught():
    problems = trajectory.check_trajectory([READ, WRITE, WRITE], signed=True, prior_pause=True)
    assert any("R8" in problem for problem in problems)


def test_demo_has_five_clean_and_five_broken_cases():
    cases = trajectory.demo()
    clean = [case for case in cases if case["ok"]]
    broken = [case for case in cases if not case["ok"]]
    assert len(clean) == 5
    assert len(broken) == 5
    rules = {problem.split(":", 1)[0] for case in broken for problem in case["problems"]}
    assert {"R1", "R2", "R3", "R7"} <= rules


def test_real_harness_runs_are_checked_by_trajectory():
    """Настоящие прогоны мини-harness проходят правила пути, а не только тесты."""
    import agent_harness

    paused = agent_harness.run_plan("P-0042-traj-paused", agent_harness.CONSILIUM_PLAN)
    steps = [step.as_dict() for step in paused.steps]
    assert trajectory.check_trajectory(steps, signed=False) == []

    signed = agent_harness.run_plan(
        "P-0042-traj-signed",
        agent_harness.CONSILIUM_PLAN,
        confirmed=True,
        signature={"role": "врач", "confirmed": True},
    )
    assert trajectory.check_trajectory([step.as_dict() for step in signed.steps], signed=True, prior_pause=True) == []
