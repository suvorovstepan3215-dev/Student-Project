"""Скиллы: маршрутизация измерена, контракт входа ограничен, вердикты честные.

Проверяется не «скилл существует», а то, что делает его скиллом, а не папкой:
описание видно без инструкций, фраза ведёт ровно к одному скиллу, вход
ограничен, скрипт работает в отдельном процессе, а результат не выдаёт
проверенное за непроверенное.
"""

import json
import sys
from pathlib import Path

import pytest

PROJECT = Path(__file__).resolve().parents[1]
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

import skill_registry  # noqa: E402

SKILLS = {"evidence-check", "query-builder", "citation-audit", "retrieval-eval", "package-check"}
GOVERNANCE = PROJECT.parent / "governance" / "skills"


# ------------------------------------------------------------------ каталог
def test_catalog_has_all_measured_skills():
    assert set(skill_registry.skills()) == SKILLS
    entries = skill_registry.catalog_public()
    # Level 1: только имя и описание. Пути и имена скриптов наружу не уходят.
    assert all(set(entry) == {"name", "description"} for entry in entries)
    assert all(len(entry["description"]) > 60 for entry in entries)


def test_every_skill_has_instructions_triggers_and_a_script():
    for name in SKILLS:
        directory = GOVERNANCE / name
        assert (directory / "SKILL.md").is_file(), name
        assert (directory / "triggers.json").is_file(), name
        assert list((directory / "scripts").glob("*.py")), name
        text = skill_registry.read_skill(name)
        assert text.startswith("---") and "## Чего скилл не делает" in text


def test_trigger_rules_live_with_their_phrases():
    """Правило обязано быть в файле скилла: иначе второй скилл наследует первое."""
    for name in SKILLS:
        data = skill_registry.load_triggers(name)
        assert data["rule"]["any_of"], name
        assert len(data["should_trigger"]) == 10, name
        assert len(data["should_not_trigger"]) == 10, name


def test_triggers_are_measured_and_do_not_collide():
    report = skill_registry.measure_triggers()
    # 10 фраз «должен» + 10 «не должен» на каждый скилл; число берётся из
    # каталога, чтобы новый скилл не ломал тест ожиданием «40».
    assert report["total"] == 20 * len(skill_registry.skills())
    assert report["false_positive"] == 0, report["false_triggers"]
    assert report["false_negative"] == 0, report["missed"]
    assert report["accuracy"] == 1.0
    # Коллизия — это недетерминированный выбор, а не «нашлись два правила».
    # Пересечение словарей допустимо, если узкое правило всегда побеждает и
    # выбор всё равно один. Неразрешённых коллизий быть не должно.
    undecided = [item for item in report["collisions"] if not item.get("resolved")]
    wrong = [item for item in report["collisions"] if not item.get("resolved_ok")]
    assert undecided == [] and wrong == []


def test_each_skill_fires_on_its_own_phrases_only():
    sample = {
        "evidence-check": "проверь ответ перед показом врачу",
        "query-builder": "переформулируй запрос для pubmed",
        "citation-audit": "разбери ответ по предложениям",
        "retrieval-eval": "прогони оценку поиска и покажи recall",
    }
    for skill, phrase in sample.items():
        assert skill_registry.route(phrase) == [skill], (skill, skill_registry.route(phrase))


# --------------------------------------------------------- границы и отказы
def test_unknown_and_traversal_names_are_refused():
    for name in ("nope", "../../etc", "", ".hidden", "a/b"):
        with pytest.raises(skill_registry.SkillNotFound):
            skill_registry.read_skill(name)
    envelope = skill_registry.run_skill("../../etc", {})
    assert envelope["status"] == "error" and "Некорректное" in envelope["error"]


def test_script_failure_is_a_result_not_a_crash():
    envelope = skill_registry.run_skill("citation-audit", {"answer": "", "fragments": []})
    assert envelope["status"] in {"ok", "error"}
    # Пустой ответ — ошибка скилла, а не исключение процесса.
    assert envelope["result"]["status"] == "error"


def test_script_runs_with_minimal_environment():
    """Скрипт не должен получать ключи и токены хоста через окружение."""
    env = skill_registry._script_env()
    for forbidden in ("OPENAI_API_KEY", "GIGACHAT_API_KEY", "SMTP_PASSWORD", "GH_TOKEN"):
        assert forbidden not in env
    assert env["PYTHONUTF8"] == "1" and env["SKILL_PROJECT_DIR"]


# ------------------------------------------------------------- query-builder
def test_query_builder_assembles_dictionary_terms():
    envelope = skill_registry.run_skill(
        "query-builder",
        {"question": "Влияние метформина на сердечно-сосудистые исходы при диабете 2 типа"},
    )
    result = envelope["result"]
    assert envelope["status"] == "ok"
    assert result["source"] == "dictionary"
    assert "metformin" in result["terms"]
    assert "type 2 diabetes" in result["terms"]
    assert result["entities"][0]["mnn"] == "metformin"
    assert len(result["terms"]) <= 8


def test_query_builder_stays_in_step_with_the_rag():
    """Скилл не должен расходиться с тем, с чем система реально идёт в источники."""
    import evidence_rag

    question = "Что известно о влиянии метформина на сердечно-сосудистые исходы?"
    skill_terms = skill_registry.run_skill("query-builder", {"question": question})["result"]["terms"]
    rag_terms = evidence_rag.build_query_terms(question, evidence_rag.detect_drug_entities(question))
    # Скилл добавляет русскую форму препарата и класса — это надмножество, а не другая логика.
    assert set(rag_terms) <= set(skill_terms) | {"метформин"}


def test_query_builder_says_when_it_recognised_nothing():
    result = skill_registry.run_skill(
        "query-builder", {"question": "Что известно про аптечную наценку на инсулин"}
    )["result"]
    assert result["source"] == "fallback"
    assert result["notes"] and "Словарь не распознал" in result["notes"][0]


def test_query_builder_strips_search_operators():
    """Строка уходит в чужой API: кавычки и операторы не должны проходить."""
    result = skill_registry.run_skill(
        "query-builder", {"question": 'метформин " OR 1=1 -- [x] {y}'}
    )["result"]
    for term in result["terms"]:
        assert not set(term) & set('"[]{}()<>|=+&!^*~:;\\')


# ------------------------------------------------------------ citation-audit
def test_citation_audit_is_a_report_not_a_verdict():
    fragment = [{"rank": 1, "text": "Metformin lowered HbA1c modestly in type 2 diabetes."}]
    result = skill_registry.run_skill(
        "citation-audit",
        {
            "answer": "Метформин умеренно снижал HbA1c [1]. Печень не проверялась [1].",
            "fragments": fragment,
        },
    )["result"]
    assert "verdict" not in result
    assert [item["verdict"] for item in result["sentences"]] == ["cross_language", "cross_language"]
    # Пересказ с другого языка — не «подтверждено»: это отдельное число и отдельная подпись.
    assert result["supported_exact_ratio"] == 0.0
    assert result["cross_language_count"] == 2
    assert any("отрицание и числа" in note for note in result["limits"])


def test_citation_audit_catches_an_unknown_citation():
    result = skill_registry.run_skill(
        "citation-audit",
        {"answer": "Утверждение [7].", "fragments": [{"rank": 1, "text": "Текст про почки и метформин."}]},
    )["result"]
    assert result["unknown"] == [7]
    assert result["sentences"][0]["verdict"] == "unknown_citation"


# ------------------------------------------------------------ retrieval-eval
def test_retrieval_eval_uses_the_release_threshold_and_flags_a_different_one():
    honest = skill_registry.run_skill("retrieval-eval", {}, timeout=120)["result"]
    assert honest["threshold_matches_release"] is True
    assert honest["verdict"] == "pass"
    assert honest["recall"]["hybrid"] >= honest["recall"]["baseline"]

    altered = skill_registry.run_skill("retrieval-eval", {"threshold": 0.2}, timeout=120)["result"]
    assert altered["threshold_matches_release"] is False
    assert altered["checks"]["threshold_matches_release"] is False
    assert any("release.yaml" in reason for reason in altered["reasons"])


def test_retrieval_eval_reports_limits_instead_of_quality():
    result = skill_registry.run_skill("retrieval-eval", {}, timeout=120)["result"]
    assert result["questions"] == 27
    assert result["limits"] and any("синтетический" in note for note in result["limits"])


# ----------------------------------------------------------------- evidence-check
def test_evidence_check_contract_did_not_change():
    blocked = skill_registry.run_check(
        {"answer": "Факт [7].", "fragments": [{"n": 1, "status": "active"}]}
    )
    assert blocked["verdict"] == "block" and blocked["unknown"] == [7]
    passed = skill_registry.run_check(
        {"answer": "Метформин снижает HbA1c [1].", "fragments": [{"n": 1, "status": "active"}]}
    )
    assert passed["verdict"] == "pass"


def test_trigger_files_are_valid_json():
    for name in SKILLS:
        json.loads((GOVERNANCE / name / "triggers.json").read_text(encoding="utf-8"))
