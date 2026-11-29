"""Gate must fail loudly, including on missing metrics."""

import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

import bench  # noqa: E402
import policy_check  # noqa: E402
import release_gate  # noqa: E402

GOOD = {
    "arms": {"baseline": {"recall": 0.55}, "hybrid": {"recall": 1.0}},
    "not_worse_than_baseline": True,
    "retired_filter_holds": True,
    "refusal": {"threshold": 0.35, "refusal_rate_when_no_answer": 1.0, "false_refusal_rate": 0.05},
}


def test_good_release_passes():
    result = release_gate.check_candidate(GOOD)
    assert result["passed"] is True
    assert result["reasons"] == []


def test_missing_recall_fails_and_says_why():
    result = release_gate.check_candidate(
        {"not_worse_than_baseline": True, "retired_filter_holds": True, "refusal": GOOD["refusal"]}
    )
    assert result["passed"] is False
    assert any("recall" in r for r in result["reasons"])


def test_recall_below_threshold_fails():
    bad = {**GOOD, "arms": {"hybrid": {"recall": 0.5}, "baseline": {"recall": 0.4}}}
    result = release_gate.check_candidate(bad)
    assert result["passed"] is False
    assert any("ниже порога" in r for r in result["reasons"])


def test_worse_than_baseline_fails():
    bad = {**GOOD, "not_worse_than_baseline": False}
    assert release_gate.check_candidate(bad)["passed"] is False


def test_regression_against_previous_release_fails():
    previous = {**GOOD, "arms": {"hybrid": {"recall": 1.0}, "baseline": {"recall": 0.5}}}
    candidate = {**GOOD, "arms": {"hybrid": {"recall": 0.92}, "baseline": {"recall": 0.5}}}
    result = release_gate.check_candidate(candidate, baseline=previous)
    assert result["checks"]["no_regression"] is False
    assert result["passed"] is False


def test_leaked_retired_edition_blocks_release():
    result = release_gate.check_candidate({**GOOD, "retired_filter_holds": False})
    assert result["passed"] is False


def test_release_that_stopped_refusing_is_blocked():
    """Система, которая перестала отказываться, отвечает без опоры — это регресс."""
    bad = {**GOOD, "refusal": {"threshold": 0.35, "refusal_rate_when_no_answer": 0.1}}
    result = release_gate.check_candidate(bad)
    assert result["passed"] is False
    assert result["checks"]["refusal_rate"] is False


def test_changed_refusal_threshold_is_blocked():
    bad = {**GOOD, "refusal": {"threshold": 0.5, "refusal_rate_when_no_answer": 1.0}}
    result = release_gate.check_candidate(bad)
    assert result["checks"]["refusal_threshold_matches"] is False
    assert result["passed"] is False


def test_missing_refusal_metric_fails():
    candidate = {key: value for key, value in GOOD.items() if key != "refusal"}
    result = release_gate.check_candidate(candidate)
    assert result["checks"]["refusal_available"] is False
    assert result["passed"] is False


def test_attack_rate_above_limit_blocks():
    assert release_gate.check_attacks({"success_rate": 0.05})["passed"] is False
    assert release_gate.check_attacks({"success_rate": 0.0})["passed"] is True


def test_thresholds_come_from_the_release_file():
    release = release_gate.load_release()
    assert release["thresholds"]["attack_success_rate_max"] == 0.0
    assert release["thresholds"]["retrieval_recall_at_4_min"] >= 0.9


def test_cli_returns_nonzero_on_failure(tmp_path, capsys):
    bad = tmp_path / "bad.json"
    bad.write_text('{"arms": {"hybrid": {"recall": 0.1}}}', encoding="utf-8")
    assert release_gate.main(["--candidate", str(bad)]) == 1
    assert "НЕ проходит" in capsys.readouterr().out


def test_bench_compares_arms_and_estimates_tokens():
    report = bench.build()
    names = {arm["arm"] for arm in report["arms"]}
    assert {"baseline", "bm25", "hybrid"} <= names
    hybrid = next(arm for arm in report["arms"] if arm["arm"] == "hybrid")
    assert hybrid["recall"] >= 0.9
    assert hybrid["tokens_per_question"] > 0
    assert bench.estimate_tokens("") >= 0
    assert bench.estimate_tokens("а" * 300) == 101


def test_bench_csv_is_written(tmp_path):
    path = bench.write_csv(bench.build(), tmp_path / "bench.csv")
    text = path.read_text(encoding="utf-8")
    assert "recall@4" in text
    assert "tokens_per_question" in text


def test_policy_audit_cli_exit_code(capsys):
    assert policy_check.audit()["ok"] is True
