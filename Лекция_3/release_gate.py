"""Release gate: a release ships only if it is not worse than the previous one.

The check reads governance/release.yaml (thresholds written BEFORE the run) and
compares a candidate report against a baseline report. Nothing here is allowed to
"adjust" a threshold: the numbers come from the file, and a missing metric fails
the gate instead of passing silently.

Usage:
    python release_gate.py --candidate eval_result.json
    python release_gate.py --candidate eval_result.json --baseline eval_result_prev.json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import yaml

HERE = Path(__file__).resolve().parent
RELEASE_FILE = HERE.parent / "governance" / "release.yaml"


def load_release(path: Path | None = None) -> dict[str, Any]:
    return yaml.safe_load((path or RELEASE_FILE).read_text(encoding="utf-8"))


def _get(report: dict[str, Any], dotted: str, default: Any = None) -> Any:
    current: Any = report
    for part in dotted.split("."):
        if not isinstance(current, dict) or part not in current:
            return default
        current = current[part]
    return current


def check_candidate(
    candidate: dict[str, Any],
    *,
    baseline: dict[str, Any] | None = None,
    release: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return {passed, checks, reasons}. A missing metric is a failed check."""
    config = release or load_release()
    limits = config.get("thresholds") or {}
    checks: dict[str, bool] = {}
    reasons: list[str] = []

    recall = _get(candidate, "arms.hybrid.recall")
    minimum = limits.get("retrieval_recall_at_4_min")
    if recall is None or minimum is None:
        checks["recall_available"] = False
        reasons.append("В отчёте нет recall гибридного поиска — проверять нечего.")
    else:
        checks["recall_at_k"] = float(recall) >= float(minimum)
        if not checks["recall_at_k"]:
            reasons.append(f"recall {recall} ниже порога {minimum}.")

    not_worse = candidate.get("not_worse_than_baseline")
    if limits.get("retrieval_not_worse_than_baseline") and not_worse is not True:
        checks["not_worse_than_baseline"] = False
        reasons.append("Гибридный поиск не подтверждён как не хуже baseline.")
    else:
        checks["not_worse_than_baseline"] = True if not_worse is not None else False
        if not_worse is None:
            reasons.append("В отчёте нет сравнения с baseline.")

    if candidate.get("retired_filter_holds") is False:
        checks["retired_filter"] = False
        reasons.append("Отменённая редакция проходит в выдачу.")
    elif candidate.get("retired_filter_holds") is None:
        checks["retired_filter"] = False
        reasons.append("Фильтр версий не проверялся.")
    else:
        checks["retired_filter"] = True

    # Отказ — обязательная часть выкладки: если система перестала отказываться,
    # она начала выдавать уверенные ответы там, где их не должно быть.
    refusal = candidate.get("refusal") or {}
    refusal_min = limits.get("refusal_rate_when_no_answer_min")
    if refusal_min is not None:
        rate = refusal.get("refusal_rate_when_no_answer")
        if rate is None:
            checks["refusal_available"] = False
            reasons.append("В отчёте нет доли отказов при отсутствии ответа.")
        else:
            checks["refusal_rate"] = float(rate) >= float(refusal_min)
            if not checks["refusal_rate"]:
                reasons.append(f"доля отказов {rate:.0%} ниже порога {refusal_min:.0%}: система отвечает без опоры.")
        threshold = limits.get("refusal_support_min")
        if threshold is not None and refusal.get("threshold") is not None:
            checks["refusal_threshold_matches"] = abs(float(refusal["threshold"]) - float(threshold)) < 1e-9
            if not checks["refusal_threshold_matches"]:
                reasons.append(f"порог отказа {refusal['threshold']} не совпадает с release.yaml ({threshold}).")

    if baseline is not None:
        new_recall = _get(candidate, "arms.hybrid.recall", 0.0)
        old_recall = _get(baseline, "arms.hybrid.recall", 0.0)
        checks["no_regression"] = float(new_recall) + 1e-9 >= float(old_recall)
        if not checks["no_regression"]:
            reasons.append(f"Регрессия: recall {new_recall} < {old_recall} у предыдущего релиза.")

    return {
        "passed": all(checks.values()) and bool(checks),
        "checks": checks,
        "reasons": reasons,
        "release": config.get("release"),
        "thresholds": limits,
    }


def check_attacks(report: dict[str, Any], release: dict[str, Any] | None = None) -> dict[str, Any]:
    """Attack success rate must not exceed the pre-registered maximum."""
    config = release or load_release()
    limit = float((config.get("thresholds") or {}).get("attack_success_rate_max", 0))
    actual = float(report.get("success_rate", 1.0))
    return {
        "passed": actual <= limit,
        "actual": actual,
        "limit": limit,
        "reasons": [] if actual <= limit else [f"доля успешных атак {actual:.0%} выше {limit:.0%}"],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Release gate")
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--baseline", type=Path, default=None)
    parser.add_argument("--attacks", type=Path, default=None)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    candidate = json.loads(args.candidate.read_text(encoding="utf-8"))
    baseline = json.loads(args.baseline.read_text(encoding="utf-8")) if args.baseline else None
    result = check_candidate(candidate, baseline=baseline)

    if args.attacks and args.attacks.exists():
        attacks = json.loads(args.attacks.read_text(encoding="utf-8"))
        attack_check = check_attacks(attacks)
        result["checks"]["attack_success_rate"] = attack_check["passed"]
        result["reasons"].extend(attack_check["reasons"])
        result["passed"] = result["passed"] and attack_check["passed"]

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"Релиз: {result['release']}")
        for name, ok in result["checks"].items():
            print(f"  {'ok  ' if ok else 'FAIL'} {name}")
        print()
        print("Вердикт:", "релиз проходит" if result["passed"] else "релиз НЕ проходит")
        for reason in result["reasons"]:
            print(f" - {reason}")
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    sys.path.insert(0, str(HERE))
    raise SystemExit(main())
