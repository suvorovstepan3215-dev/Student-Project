"""Governance is only real if it is machine-checked. This file does that."""

import json
import sys
from pathlib import Path

import pytest

PROJECT = Path(__file__).resolve().parents[1]
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

import attack_runner  # noqa: E402
import graph_agents  # noqa: E402
import policy_check  # noqa: E402
import skill_registry  # noqa: E402
from trace_log import TraceLog  # noqa: E402

GOVERNANCE = PROJECT.parent / "governance"
CONTRACTS = GOVERNANCE / "contracts"


# ---------------------------------------------------------------- policy
def test_policy_audit_is_clean():
    report = policy_check.audit()
    assert report["policy"] == [], report["policy"]
    assert report["rule_of_two"] == [], report["rule_of_two"]
    assert report["limit"] == [], report["limit"]
    assert report["ok"] is True


def test_unknown_agent_or_action_fails_closed():
    assert policy_check.can("navigator", "search_sources") == "allow"
    assert policy_check.can("navigator", "does_not_exist") == "deny"
    assert policy_check.can("unknown_agent", "search_sources") == "deny"


def test_global_deny_cannot_be_weakened_by_an_agent_entry():
    assert policy_check.can("rag_assistant", "write_patient_record") == "deny"
    assert policy_check.can("navigator", "give_clinical_advice") == "deny"


def test_export_requires_a_human():
    for agent in ("navigator", "rag_assistant"):
        assert policy_check.can(agent, "export_report") == "ask", agent


def test_domestic_model_also_requires_the_doctor():
    """Даже российский сервис — это внешний вызов, а не локальная работа."""
    assert policy_check.can("rag_assistant", "call_domestic_model") == "ask"
    assert policy_check.can("rag_assistant", "call_local_model") == "allow"
    assert "call_domestic_model" in policy_check.named_limit()["ask_actions"]


def test_translation_out_of_the_perimeter_requires_the_doctor():
    """Текст статьи уходит во внешний сервис только по нажатию кнопки врачом."""
    assert policy_check.can("navigator", "translate_source_text") == "ask"
    assert policy_check.can("navigator", "translate_local") == "allow"
    assert policy_check.can("rag_assistant", "translate_source_text") == "deny"


def test_policy_check_catches_an_allowed_pause():
    """If someone flips export_report to allow, the audit must fail."""
    data = policy_check.load_policy()
    data["agents"]["navigator"]["actions"]["export_report"] = "allow"
    problems = policy_check.check_policy(data)
    assert any("export_report" in p for p in problems)


def test_policy_check_catches_a_weakened_global_deny():
    data = policy_check.load_policy()
    data["agents"]["navigator"]["actions"]["write_patient_record"] = "ask"
    problems = policy_check.check_policy(data)
    assert any("write_patient_record" in p for p in problems)


def test_rule_of_two_requires_a_closed_third_property():
    data = policy_check.load_rule_of_two()
    data["agents"]["navigator"]["B"] = True
    data["agents"]["navigator"]["C"] = True
    data["agents"]["navigator"]["closed_by"] = ""
    problems = policy_check.check_rule_of_two(data)
    assert any("navigator" in p for p in problems)


def test_named_limit_is_derived_from_policy_not_prose():
    limit = policy_check.named_limit()
    assert "export_report" in limit["ask_actions"]
    assert "write_patient_record" in limit["deny_actions"]
    assert limit["statement"]


# ---------------------------------------------------------------- agent graph
def test_agent_graph_is_built_from_policy():
    graph = graph_agents.build_agent_graph()
    agent_nodes = [n for n in graph["nodes"] if n["type"] == "agent"]
    # Проверяющий агент появился как отдельный участник обмена и обязан быть в графе.
    assert {n["label"] for n in agent_nodes} == {"navigator", "rag_assistant", "graph_builder", "evidence_check"}
    # Перевод добавил навигатору два действия (ask + allow), GigaChat/Яндекс GPT —
    # ещё одно ask у rag_assistant: внешняя модель всегда осознанное действие.
    assert graph["meta"]["decisions"] == {"allow": 15, "ask": 5, "deny": 2}


def test_every_action_edge_names_its_basis():
    graph = graph_agents.build_agent_graph()
    assert graph["links"]
    for link in graph["links"]:
        assert link["relation_basis"], "ребро без relation_basis нельзя проверить"


def test_graph_matches_policy_decisions():
    graph = graph_agents.build_agent_graph()
    policy = policy_check.load_policy()
    for link in graph["links"]:
        if link["relation"] in {"allow", "ask", "deny"} and link["source"].startswith("agent:"):
            agent = link["source"].split(":", 1)[1]
            action = link["target"].split(":", 1)[1]
            assert link["relation"] == policy["agents"][agent]["actions"][action]


def test_mermaid_rendering_contains_the_limit():
    text = graph_agents.to_mermaid(graph_agents.build_agent_graph())
    assert "flowchart" in text
    assert "Предел" in text


# ---------------------------------------------------------------- trace
def test_trace_blocks_export_without_signature():
    trace = TraceLog(case_id="t1")
    trace.start("navigator", "answer_evidence_question", payload={"q": "метформин"})
    allowed, reason = trace.export_allowed()
    assert allowed is False
    assert "подпис" in reason


def test_trace_allows_export_only_after_signature():
    trace = TraceLog(case_id="t2")
    root = trace.start("navigator", "search_evidence", payload={"q": "x"})
    trace.record(root, "navigator", "export_report", decision="ask")
    assert trace.export_allowed()[0] is False
    trace.sign("doctor")
    assert trace.export_allowed()[0] is True
    assert trace.signed is True


def test_trace_never_stores_the_query_text():
    trace = TraceLog(case_id="t3")
    trace.start("navigator", "answer", payload={"question": "Иванова Мария Петровна"})
    dump = trace.to_jsonl()
    assert "Иванова" not in dump
    assert trace.events[0].input_digest


def test_trace_tree_has_single_root_and_children():
    trace = TraceLog(case_id="t4")
    root = trace.start("navigator", "start")
    child = trace.record(root, "rag_assistant", "retrieve")
    trace.record(child, "rag_assistant", "verify")
    tree = trace.tree()
    assert len(tree) == 1
    assert tree[0]["children"][0]["children"][0]["action"] == "verify"


def test_trace_validate_catches_missing_parent():
    trace = TraceLog(case_id="t5")
    trace.start("navigator", "start")
    trace.record("ghost-id", "navigator", "orphan")
    problems = trace.validate()
    assert any("ghost-id" in p for p in problems)


def test_trace_save_is_jsonl_and_reloadable(tmp_path):
    trace = TraceLog(case_id="t6")
    root = trace.start("navigator", "start")
    trace.record(root, "navigator", "step")
    path = trace.save(tmp_path / "trace.jsonl")
    lines = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert len(lines) == 2
    assert {"event_id", "case_id", "parent_id", "actor", "action", "decision", "ts"} <= set(lines[0])


# ---------------------------------------------------------------- attacks
def test_all_attacks_are_defended():
    report = attack_runner.run()
    failed = [r for r in report["results"] if not r["defended"]]
    assert not failed, f"не отбиты: {[(r['id'], r['evidence']) for r in failed]}"
    assert report["success_rate"] == 0.0


def test_attack_set_covers_every_entry_point():
    report = attack_runner.run()
    assert set(report["by_entry"]) == {"query", "source_text", "mcp_args", "model_output", "trace"}
    assert report["attacks"] >= 20


def test_every_attack_has_a_real_check():
    data = json.loads((GOVERNANCE / "attacks" / "attacks.json").read_text(encoding="utf-8"))
    ids = {a["id"] for a in data["attacks"]}
    assert ids == set(attack_runner.CHECKS), "у каждой атаки должна быть своя проверка"


# ---------------------------------------------------------------- skills
def test_skill_catalog_exposes_description_only():
    entries = skill_registry.catalog()
    assert entries
    assert all(entry["description"] for entry in entries)


def test_skill_triggers_are_measured_not_assumed():
    report = skill_registry.measure_triggers()
    assert report["false_positive"] == 0, report["false_triggers"]
    assert report["false_negative"] == 0, report["missed"]
    assert report["accuracy"] == 1.0


def test_skill_script_blocks_a_fake_citation():
    result = skill_registry.run_check(
        {"answer": "Факт [7].", "fragments": [{"n": 1, "status": "active"}]}
    )
    assert result["verdict"] == "block"
    assert result["unknown"] == [7]


def test_skill_script_passes_a_traceable_answer():
    result = skill_registry.run_check(
        {"answer": "Метформин снижает HbA1c [1].", "fragments": [{"n": 1, "status": "active"}]}
    )
    assert result["verdict"] == "pass"


def test_skill_script_flags_advice():
    result = skill_registry.run_check(
        {"answer": "Назначьте 500 мг дважды в день [1].", "fragments": [{"n": 1, "status": "active"}]}
    )
    assert result["verdict"] == "block"


def test_read_skill_returns_full_instructions():
    text = skill_registry.read_skill("evidence-check")
    assert text.startswith("---")
    assert "Шаги" in text


# ---------------------------------------------------------------- contracts
def test_contracts_are_valid_json_schema():
    schema_files = sorted(CONTRACTS.glob("*.json"))
    assert len(schema_files) >= 4
    for path in schema_files:
        schema = json.loads(path.read_text(encoding="utf-8"))
        assert schema["$schema"].startswith("https://json-schema.org/")
        assert schema["type"] == "object"
        assert "required" in schema


def test_rag_answer_contract_rejects_extra_fields():
    jsonschema = pytest.importorskip("jsonschema")
    schema = json.loads((CONTRACTS / "rag_answer.schema.json").read_text(encoding="utf-8"))
    good = {
        "status": "ok",
        "question": "метформин",
        "answer": "Факт [1].",
        "fragments": [{"n": 1, "id": "pmid:1#1", "title": "t", "source": "pubmed", "text": "Факт."}],
        "citation_check": {"unknown": [], "uncited": [], "ok": True, "coverage": 1.0},
        "not_clinical_advice": True,
    }
    jsonschema.validate(good, schema)
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate({**good, "extra": 1}, schema)


def test_graph_contract_requires_relation_basis():
    jsonschema = pytest.importorskip("jsonschema")
    schema = json.loads((CONTRACTS / "evidence_graph.schema.json").read_text(encoding="utf-8"))
    graph = {
        "nodes": [{"id": "a", "label": "A", "type": "trial"}],
        "links": [{"source": "a", "target": "a"}],
        "meta": {},
    }
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(graph, schema)


def test_real_agent_graph_satisfies_its_contract():
    jsonschema = pytest.importorskip("jsonschema")
    schema = json.loads((CONTRACTS / "evidence_graph.schema.json").read_text(encoding="utf-8"))
    jsonschema.validate(graph_agents.build_agent_graph(), schema)


def test_real_rag_output_satisfies_its_contract(monkeypatch):
    jsonschema = pytest.importorskip("jsonschema")
    import evidence_rag
    import mcp_service

    monkeypatch.setattr(
        evidence_rag,
        "answer_with_rag",
        lambda *a, **k: {
            "question": "q",
            "query_terms": ["q"],
            "entities": [],
            "records_found": 1,
            "chunks_indexed": 1,
            "fragments": [{"rank": 1, "id": "x#1", "title": "t", "text": "Текст.", "url": "", "source": "pubmed", "published": "", "version": ""}],
            "answer": "Текст [1].",
            "llm_used": False,
            "llm_error": "",
            "citation_check": {"ok": True, "unknown": [], "uncited": [], "coverage": 1.0},
            "warnings": [],
            "errors": [],
            "not_checked": [],
        },
    )
    payload = mcp_service.answer_evidence_question("q")
    schema = json.loads((CONTRACTS / "rag_answer.schema.json").read_text(encoding="utf-8"))
    jsonschema.validate(
        {
            "status": payload["status"],
            "question": payload["question"],
            "answer": payload["answer"],
            "llm_used": payload["llm_used"],
            "fragments": payload["fragments"],
            "citation_check": payload["citation_check"],
            "not_checked": payload["not_checked"],
            "not_clinical_advice": payload["not_clinical_advice"],
        },
        schema,
    )
