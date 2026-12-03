#!/usr/bin/env python3
"""citation-audit: per-sentence report of how an answer rests on its fragments.

Reads ``{"answer": "...", "fragments": [{"rank": 1, "text": "..."}]}`` from stdin.

Проверка лексическая и детерминированная — та же, что в `claim_check.py`, без
модели-судьи. Скилл не оценивает клиническую верность: он показывает, на чём
держится фраза, а решает врач.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

PROJECT_DIR = Path(os.environ.get("SKILL_PROJECT_DIR") or Path(__file__).resolve().parents[4])
sys.path.insert(0, str(PROJECT_DIR))

# Вердикты, которые означают «ссылка есть, но фраза не подтверждена».
PROBLEM_VERDICTS = (
    "unsupported",
    "negation_conflict",
    "unknown_citation",
    "number_mismatch",
    "direction_conflict",
    "mixed_polarity",
    "uncited",
)
OK_VERDICTS = ("supported", "cross_language")


def audit(answer: str, fragments: list[dict[str, Any]]) -> dict[str, Any]:
    from claim_check import verify_answer
    from evidence_index import check_citations

    answer = str(answer or "")
    if not answer.strip():
        return {"status": "error", "error": "Пустой ответ: разбирать нечего."}

    allowed = [int(fragment.get("rank", fragment.get("n", 0)) or 0) for fragment in fragments]
    allowed = [value for value in allowed if value]
    citations = check_citations(answer, allowed)
    checks = verify_answer(answer, fragments)

    sentences = checks["sentences"]
    total = len(sentences) or 1
    ok = sum(1 for item in sentences if item.get("verdict") in OK_VERDICTS)
    exact = sum(1 for item in sentences if item.get("verdict") == "supported")
    problem = [item for item in sentences if item.get("verdict") in PROBLEM_VERDICTS]
    # Отсутствие ссылки — тоже проблема, но другой природы: это не искажение,
    # а непрослеживаемость. Держим их раздельно, чтобы не смешивать в отчёте.
    uncited = [item for item in problem if item.get("verdict") == "uncited"]
    distorted = [item for item in problem if item.get("verdict") != "uncited"]
    # cross_language — это не «подтверждено», а «проверены только отрицание и
    # числа». Смешивать его с supported в одном числе значило бы обещать больше,
    # чем проверено, поэтому он считается и называется отдельно.
    cross_language = [item for item in sentences if item.get("verdict") == "cross_language"]

    return {
        "status": "ok",
        "sentences": sentences,
        "coverage": citations["coverage"],
        "supported_ratio": round(ok / total, 3),
        "supported_exact_ratio": round(exact / total, 3),
        "cited": citations["cited"],
        "allowed": citations["allowed"],
        "unknown": citations["unknown"],
        "uncited": [item.get("sentence") for item in uncited],
        "problem_sentences": problem,
        "distorted": [item.get("sentence") for item in distorted],
        "cross_language": [item.get("sentence") for item in cross_language],
        "cross_language_count": len(cross_language),
        "counts": checks.get("counts", {}),
        "limits": [
            "Проверка лексическая: перефраз без общих терминов даст unsupported, хотя может быть верным.",
            "Числа сверяются как токены, а не как величины.",
            "Отрицание ловится по списку маркеров, а не по синтаксису.",
            "Проверяется опора на фрагмент, а не клиническая правильность.",
            "cross_language значит «источник на другом языке, проверены только отрицание и числа».",
        ],
        "not_clinical_advice": True,
    }


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        print(json.dumps({"status": "error", "error": "на входе не JSON"}, ensure_ascii=False))
        return 2
    fragments = payload.get("fragments") or payload.get("citations") or []
    if not isinstance(fragments, list):
        fragments = []
    result = audit(str(payload.get("answer") or ""), [f for f in fragments if isinstance(f, dict)])
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
