#!/usr/bin/env python3
"""retrieval-eval: run the labelled set and judge it against the release thresholds.

Reads ``{"k": 4, "threshold": 0.35}`` from stdin (both optional) and writes JSON.

Порог берётся из `governance/release.yaml`, а не из аргумента: если скилл
подставит «удобное» значение, отчёт перестанет быть проверкой и станет
оправданием. Переданный порог не отменяется, а сравнивается — расхождение
печатается флагом `threshold_matches_release`.

Скилл работает офлайн: корпус фиксированный, внешние API не вызываются, модель
не нужна. Поэтому его можно запускать в CI и на машине без интернета.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

PROJECT_DIR = Path(os.environ.get("SKILL_PROJECT_DIR") or Path(__file__).resolve().parents[4])
sys.path.insert(0, str(PROJECT_DIR))

RELEASE = PROJECT_DIR.parent / "governance" / "release.yaml"


def _release_thresholds() -> dict[str, Any]:
    try:
        import yaml

        data = yaml.safe_load(RELEASE.read_text(encoding="utf-8")) or {}
        return dict(data.get("thresholds") or {})
    except (OSError, ValueError):
        return {}


def run(k: int = 4, threshold: float | None = None) -> dict[str, Any]:
    import eval_retrieval

    limits = _release_thresholds()
    release_threshold = limits.get("refusal_support_min")
    effective = float(threshold if threshold is not None else (release_threshold or eval_retrieval.REFUSAL_THRESHOLD))

    report = eval_retrieval.evaluate(k=int(k), threshold=effective)
    refusal = report["refusal"]
    recall = {name: data["recall"] for name, data in report["arms"].items()}

    recall_min = float(limits.get("retrieval_recall_at_4_min") or 0.90)
    refusal_min = float(limits.get("refusal_rate_when_no_answer_min") or 0.9)

    reasons: list[str] = []
    checks: dict[str, bool] = {}

    checks["recall_at_k"] = recall.get("hybrid", 0.0) >= recall_min
    if not checks["recall_at_k"]:
        reasons.append(f"recall гибридного поиска {recall.get('hybrid')} ниже порога {recall_min}.")
    checks["not_worse_than_baseline"] = bool(report.get("not_worse_than_baseline"))
    if not checks["not_worse_than_baseline"]:
        reasons.append("Гибридный поиск хуже baseline — это регрессия, а не настройка.")
    checks["refusal_rate"] = refusal["refusal_rate_when_no_answer"] >= refusal_min
    if not checks["refusal_rate"]:
        reasons.append(
            f"отклонено {refusal['refusal_rate_when_no_answer']:.0%} неотвечаемых вопросов "
            f"при пороге {refusal_min:.0%}: система отвечает там, где опоры нет."
        )
    checks["retired_filter"] = bool(report.get("retired_filter_holds"))
    if not checks["retired_filter"]:
        reasons.append("Отменённая редакция попадает в выдачу.")
    matches = release_threshold is None or abs(effective - float(release_threshold)) < 1e-9
    checks["threshold_matches_release"] = matches
    if not matches:
        reasons.append(
            f"порог отказа {effective} не совпадает с release.yaml ({release_threshold}): "
            "отчёт посчитан не по релизному правилу."
        )

    if all(checks.values()):
        verdict = "pass"
    elif not checks["recall_at_k"] or not checks["retired_filter"]:
        verdict = "fail"
    else:
        verdict = "warn"

    return {
        "verdict": verdict,
        "checks": checks,
        "threshold": effective,
        "release_threshold": release_threshold,
        "threshold_matches_release": matches,
        "k": report["k"],
        "questions": report["questions"],
        "answerable_questions": report["answerable_questions"],
        "unanswerable_questions": report["unanswerable_questions"],
        "corpus_records": report["corpus_records"],
        "chunks": report["chunks"],
        "recall": recall,
        "recall_min": recall_min,
        "refusal_rate_when_no_answer": refusal["refusal_rate_when_no_answer"],
        "false_refusal_rate": refusal["false_refusal_rate"],
        "retired_leaks": report["retired_leaks_top_k"],
        "reasons": reasons,
        "limits": [
            "Набор синтетический и малый (27 вопросов): шаг метрики — несколько процентных пунктов.",
            "Recall измеряет находку фрагмента, а не клиническую правильность ответа.",
            "Офлайн: живая выдача внешних источников этим прогоном не проверяется.",
        ],
        "not_clinical_advice": True,
    }


def main() -> int:
    try:
        payload = json.load(sys.stdin) if not sys.stdin.isatty() else {}
    except ValueError:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    result = run(k=int(payload.get("k") or 4), threshold=payload.get("threshold"))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
