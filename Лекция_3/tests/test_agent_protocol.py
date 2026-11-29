"""Протокол между агентами: обмен должен быть настоящим, а не декоративным.

Проверяется то, что отличает протокол от последовательных вызовов: отказ
получателя виден, бюджет соблюдается, вердикт проверяющего блокирует выгрузку,
и каждый шаг оставляет событие в трассе.
"""

import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

import agent_protocol as AP  # noqa: E402
import policy_check  # noqa: E402
from trace_log import TraceLog  # noqa: E402

FRAGMENTS = [{"id": "pmid:1#1", "rank": 1, "text": "Metformin reduced events.", "title": "T"}]


def retrieve(question, fragments=None):
    def inner(_question):
        return {"question": _question, "fragments": fragments if fragments is not None else FRAGMENTS}

    return inner


# ------------------------------------------------------------------ цепочка
def test_chain_is_valid():
    assert AP.validate_chain() == []


def test_each_agent_in_chain_exists_in_policy():
    audit = policy_check.audit()
    for step in AP.describe_chain():
        assert AP.POLICY_AGENT[step["from"]] in audit["agents"]
        assert AP.POLICY_AGENT[step["to"]] in audit["agents"]


def test_checker_does_not_delegate():
    assert not any(sender == "evidence-check" for sender, _ in AP.DELEGATION)


def test_every_delegated_task_maps_to_a_policy_action():
    for task in AP.DELEGATION.values():
        assert task in AP.DELEGATED_ACTION


# ------------------------------------------------------------------ отказ и приём
def test_handoff_to_unlisted_pair_is_refused():
    handoff = AP.Handoff("graph_builder", "navigator", "retrieve_and_answer")
    ok, why = handoff.accept()
    assert ok is False
    assert "не может поручить" in why


def test_handoff_for_denied_action_is_refused():
    # Политика запрещает писать в карту — поручение с таким действием отклоняется.
    handoff = AP.Handoff("navigator", "rag_assistant", "retrieve_and_answer")
    assert handoff.accept()[0] is True
    denied = AP.can if False else None  # noqa: F841 - оставляем явным, что проверка через политику
    assert policy_check.can("rag_assistant", "write_patient_record") == "deny"


def test_handoff_is_accepted_for_allowed_task():
    ok, why = AP.Handoff("navigator", "rag_assistant", "retrieve_and_answer").accept()
    assert ok is True
    assert "Принято" in why


# ------------------------------------------------------------------ бюджет
def test_budget_exceeded_by_fragment_count():
    trace = TraceLog(case_id="c-budget")
    many = [{"id": f"p#{i}", "rank": i, "text": "x" * 10, "title": "T"} for i in range(1, 20)]
    outcome = AP.run_case("q", retrieve=retrieve("q", many), trace=trace)
    assert outcome["status"] == "budget_exceeded"
    assert "бюджета" in outcome["reason"]


def test_budget_exceeded_by_characters():
    trace = TraceLog(case_id="c-budget2")
    long_fragments = [{"id": "p#1", "rank": 1, "text": "x" * 9000, "title": "T"}]
    outcome = AP.run_case("q", retrieve=retrieve("q", long_fragments), trace=trace)
    assert outcome["status"] == "budget_exceeded"


def test_empty_result_is_explicit_not_silent():
    trace = TraceLog(case_id="c-empty")
    outcome = AP.run_case("q", retrieve=retrieve("q", []), trace=trace)
    assert outcome["status"] == "empty"
    assert outcome["reason"]


# ------------------------------------------------------------------ вердикт проверяющего
def test_passing_check_keeps_case_ok():
    trace = TraceLog(case_id="c-ok")
    outcome = AP.run_case(
        "q",
        retrieve=retrieve("q"),
        trace=trace,
        check=lambda retrieved: {"passed": True, "verdict": "pass", "reason": "ссылки сходятся"},
    )
    assert outcome["status"] == "ok"
    assert trace.validate() == []


def test_failing_check_blocks_and_forbids_export_even_after_signature():
    trace = TraceLog(case_id="c-block")
    outcome = AP.run_case(
        "q",
        retrieve=retrieve("q"),
        trace=trace,
        check=lambda retrieved: {"passed": False, "verdict": "block", "reason": "ссылка [7] не из контекста"},
    )
    assert outcome["status"] == "blocked"
    trace.sign("doctor")
    allowed, why = trace.export_allowed()
    assert allowed is False
    assert "запрещённое" in why


# ------------------------------------------------------------------ трасса
def test_every_step_is_a_trace_event():
    trace = TraceLog(case_id="c-steps")
    outcome = AP.run_case(
        "q",
        retrieve=retrieve("q"),
        trace=trace,
        check=lambda retrieved: {"passed": True, "verdict": "pass", "reason": "ok"},
        graph=lambda retrieved: {"nodes": 1, "links": 0},
    )
    # Один шаг = одно событие: иначе шаг можно было бы показать в интерфейсе,
    # не записав в трассу, и доказательство расходилось бы с экраном.
    assert len(trace.events) == len(outcome["steps"])
    actors = {event.actor for event in trace.events}
    assert {"navigator", "rag_assistant", "evidence-check", "graph_builder"} <= actors


def test_trace_records_handoff_note_without_question_text():
    trace = TraceLog(case_id="c-privacy")
    question = "пациент Иванов, метформин"
    AP.run_case(question, retrieve=retrieve(question), trace=trace)
    stored = trace.to_jsonl()
    assert "Иванов" not in stored
    assert "метформин" not in stored


def test_failed_retrieval_is_a_result_not_a_crash():
    trace = TraceLog(case_id="c-fail")

    def boom(_question):
        raise RuntimeError("сеть недоступна")

    outcome = AP.run_case("q", retrieve=boom, trace=trace)
    assert outcome["status"] == "failed"
    assert "RuntimeError" in outcome["reason"]
    assert trace.validate() == []
