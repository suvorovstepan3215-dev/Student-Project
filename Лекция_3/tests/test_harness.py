"""Harness: таблица метрик, пороги из файла, отсутствие метрики — FAIL.

Проверка harness проверяется отдельно, потому что отчёт, который «всегда
проходит», хуже отсутствия отчёта: он создаёт уверенность без основания.
"""

import importlib.util
import json
import sys
from pathlib import Path

import pytest

PROJECT = Path(__file__).resolve().parents[1]
ROOT = PROJECT.parent
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))


def load_harness():
    path = ROOT / "tools" / "harness.py"
    spec = importlib.util.spec_from_file_location("harness_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def harness():
    return load_harness()


def blocks(**overrides):
    base = {
        "tests": {"ok": True, "counts": {"passed": 500, "failed": 0, "errors": 0}},
        "attacks": {"success_rate": 0.0, "defended": 29, "attacks": 29},
        "eval": {
            "recall": {"baseline": 0.55, "bm25": 0.95, "hybrid": 1.0, "hybrid_expanded": 1.0},
            "not_worse_than_baseline": True,
            "refusal_rate_when_no_answer": 1.0,
            "retired_leaks": 0,
        },
        # Сложный набор: без этих полей harness честно считает метрику
        # отсутствующей, а отсутствие метрики — FAIL, а не пропуск.
        "hard": {
            "questions": 25,
            "fragments": 25,
            "random_recall_at_k": 0.267,
            "recall_at_k": 1.0,
            "mrr_at_k": 0.706,
            "hit_at_1": 0.526,
            "refusal_rate_when_no_answer": 1.0,
            "false_refusal_rate": 0.053,
            "retired_leaks": 0,
            "evidence_substitutions": 7,
        },
        "skills": {"accuracy": 1.0, "phrases": 80, "collisions": [], "skills": ["a", "b", "c", "d"]},
        "latency": {"p95_ms": 60},
        "policy": {"ok": True},
        "tables": {"ok": True, "policy_rows": 31, "agents": 4},
        "mcp": {"ok": True, "tools": 23, "skills": ["a", "b", "c", "d"]},
    }
    base.update(overrides)
    return base


THRESHOLDS = {
    "attack_success_rate_max": 0.0,
    "retrieval_recall_at_4_min": 0.9,
    "refusal_rate_when_no_answer_min": 0.9,
    "hard_retrieval_mrr_at_5_min": 0.65,
    "hard_refusal_rate_when_no_answer_min": 0.9,
    "hard_false_refusal_rate_max": 0.10,
    "hard_retired_leaks_max": 0,
    "hard_evidence_substitutions_max": 7,
    "p95_latency_seconds_max": 30,
}


def test_every_metric_has_a_value_a_threshold_and_a_verdict(harness):
    checks = harness.evaluate_checks(blocks(), THRESHOLDS)
    assert checks
    for item in checks:
        assert set(item) == {"metric", "value", "threshold", "direction", "ok", "note"}
        assert isinstance(item["ok"], bool)


def test_a_healthy_run_passes(harness):
    checks = harness.evaluate_checks(blocks(), THRESHOLDS)
    assert all(item["ok"] for item in checks), [item for item in checks if not item["ok"]]


@pytest.mark.parametrize(
    ("override", "metric"),
    [
        ({"attacks": {"success_rate": 0.05, "defended": 28, "attacks": 29}}, "attacks.success_rate"),
        ({"tests": {"ok": False, "counts": {"passed": 10, "failed": 2}}}, "tests.failed"),
        (
            {"eval": {"recall": {"hybrid_expanded": 0.5}, "not_worse_than_baseline": True,
                      "refusal_rate_when_no_answer": 1.0, "retired_leaks": 0}},
            "eval.recall_at_4_hybrid",
        ),
        (
            {"eval": {"recall": {"hybrid_expanded": 1.0}, "not_worse_than_baseline": False,
                      "refusal_rate_when_no_answer": 1.0, "retired_leaks": 0}},
            "eval.not_worse_than_baseline",
        ),
        ({"skills": {"accuracy": 0.9, "phrases": 80, "collisions": [], "skills": ["a"]}}, "skills.trigger_accuracy"),
        ({"skills": {"accuracy": 1.0, "phrases": 80, "collisions": [{"phrase": "x"}], "skills": ["a"]}},
         "skills.collisions"),
        ({"latency": {"p95_ms": 45_000}}, "latency.p95_ms_offline"),
        ({"mcp": {"ok": False, "tools": 0, "skills": []}}, "mcp.tools"),
        ({"policy": {"ok": False}}, "policy.ok"),
    ],
)
def test_a_degraded_metric_fails_the_run(harness, override, metric):
    checks = {item["metric"]: item for item in harness.evaluate_checks(blocks(**override), THRESHOLDS)}
    assert checks[metric]["ok"] is False


def test_a_missing_metric_is_a_failure_not_a_skip(harness):
    """Пустой блок — это не «проверять нечего», а провал: отчёт обязан это сказать."""
    checks = {item["metric"]: item for item in harness.evaluate_checks({}, THRESHOLDS)}
    assert checks["eval.recall_at_4_hybrid"]["ok"] is False
    assert checks["attacks.success_rate"]["ok"] is False
    assert checks["latency.p95_ms_offline"]["ok"] is False
    assert checks["policy.ok"]["ok"] is False


def test_thresholds_come_from_the_release_file(harness):
    release = harness._yaml_release()
    thresholds = release["thresholds"]
    checks = {item["metric"]: item for item in harness.evaluate_checks(blocks(), thresholds)}
    assert checks["attacks.success_rate"]["threshold"] == thresholds["attack_success_rate_max"]
    assert checks["eval.recall_at_4_hybrid"]["threshold"] == thresholds["retrieval_recall_at_4_min"]
    assert checks["latency.p95_ms_offline"]["threshold"] == thresholds["p95_latency_seconds_max"] * 1000


def test_comparison_marks_a_regression_in_the_right_direction(harness):
    report = {"checks": harness.evaluate_checks(blocks(), THRESHOLDS)}
    baseline_blocks = blocks(latency={"p95_ms": 20}, attacks={"success_rate": 0.0, "defended": 29, "attacks": 29})
    baseline = {"checks": harness.evaluate_checks(baseline_blocks, THRESHOLDS)}
    rows = {row["metric"]: row for row in harness.compare(report, baseline)}
    # Латентность выросла с 20 до 60 мс (трёхкратно) — это регрессия (direction=max).
    assert rows["latency.p95_ms_offline"]["delta"] == 40
    assert rows["latency.p95_ms_offline"]["regressed"] is True

    # Небольшой рост — шум машины, а не регресс. Без допуска отчёт каждый раз
    # показывал бы «регресс» на одном и том же коде.
    noisy = {"checks": harness.evaluate_checks(blocks(latency={"p95_ms": 70}), THRESHOLDS)}
    rows = {row["metric"]: row for row in harness.compare(report, noisy)}
    assert rows["latency.p95_ms_offline"]["delta"] == -10  # 60 → 70: дельта считается от базы
    assert rows["latency.p95_ms_offline"]["regressed"] is False
    assert rows["latency.p95_ms_offline"]["within_noise"] is True

    better = {"checks": harness.evaluate_checks(blocks(latency={"p95_ms": 50000}), THRESHOLDS)}
    rows = {row["metric"]: row for row in harness.compare(report, better)}
    # Латентность упала — не регрессия.
    assert rows["latency.p95_ms_offline"]["regressed"] is False

    # Метрики качества допуска не имеют: падение recall на любую величину — регресс.
    weak_eval = dict(blocks()["eval"])
    weak_eval["recall"] = {"baseline": 0.55, "bm25": 0.95, "hybrid": 1.0, "hybrid_expanded": 0.99}
    weak = {"checks": harness.evaluate_checks(blocks(eval=weak_eval), THRESHOLDS)}
    # compare(новый, база): слабый прогон идёт первым, база — вторым.
    rows = {row["metric"]: row for row in harness.compare(weak, report)}
    assert rows["eval.recall_at_4_hybrid"]["regressed"] is True


def test_release_has_thresholds_for_everything_the_harness_checks(harness):
    thresholds = harness._yaml_release()["thresholds"]
    for name in (
        "retrieval_recall_at_4_min",
        "refusal_rate_when_no_answer_min",
        "attack_success_rate_max",
        "p95_latency_seconds_max",
    ):
        assert name in thresholds


def test_report_is_written_and_carries_limits(harness, tmp_path, monkeypatch):
    monkeypatch.setattr(harness, "REPORT_PATH", tmp_path / "report.json")
    # Медленные блоки подменены: тест проверяет сборку отчёта, а не прогон всего.
    monkeypatch.setattr(harness, "run_tests", lambda: {"ok": True, "counts": {"passed": 1, "failed": 0}})
    monkeypatch.setattr(harness, "run_attacks", lambda: {"success_rate": 0.0, "defended": 29, "attacks": 29})
    monkeypatch.setattr(harness, "run_eval", lambda: {"recall": {"hybrid_expanded": 1.0}, "not_worse_than_baseline": True,
                                                      "refusal_rate_when_no_answer": 1.0, "retired_leaks": 0})
    monkeypatch.setattr(harness, "run_bench", lambda: {"arms": []})
    monkeypatch.setattr(harness, "run_policy", lambda: {"ok": True})
    monkeypatch.setattr(harness, "run_skills", lambda: {"accuracy": 1.0, "phrases": 80, "collisions": [], "skills": ["a", "b", "c"]})
    monkeypatch.setattr(harness, "run_latency", lambda: {"p95_ms": 10})
    monkeypatch.setattr(harness, "run_store", lambda: {"available": False})
    monkeypatch.setattr(harness, "run_mcp", lambda: {"ok": True, "tools": 23, "skills": []})
    monkeypatch.setattr(harness, "run_tables", lambda: {"ok": True, "policy_rows": 31, "agents": 4})

    exit_code = harness.main(["--fast"])
    report = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))
    assert exit_code == 0 and report["passed"] is True
    assert report["limits"] and any("Модель не вызывается" in note for note in report["limits"])
    assert report["environment"]["python"]


def test_hard_set_regression_is_caught(harness):
    """Падение MRR на сложном наборе должно быть регрессом, а не «шумом».

    Лёгкий набор насыщен и упасть не может; если проверять только его, поломка
    ранжирования пройдёт незамеченной.
    """
    checks = harness.evaluate_checks(blocks(hard={**blocks()["hard"], "mrr_at_k": 0.5}), THRESHOLDS)
    failed = [item for item in checks if not item["ok"]]
    assert [item["metric"] for item in failed] == ["hard.mrr_at_5"]


def test_hard_false_refusal_is_caught(harness):
    """Ложный отказ — худший исход: он прячет ответ, который у нас был."""
    checks = harness.evaluate_checks(
        blocks(hard={**blocks()["hard"], "false_refusal_rate": 0.3}), THRESHOLDS
    )
    failed = [item for item in checks if not item["ok"]]
    assert [item["metric"] for item in failed] == ["hard.false_refusal"]


def test_hard_substitution_and_retired_leaks_are_caught(harness):
    checks = harness.evaluate_checks(
        blocks(hard={**blocks()["hard"], "retired_leaks": 1, "evidence_substitutions": 9}),
        THRESHOLDS,
    )
    failed = sorted(item["metric"] for item in checks if not item["ok"])
    assert failed == ["hard.evidence_substitutions", "hard.retired_leaks"]
