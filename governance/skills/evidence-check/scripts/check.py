#!/usr/bin/env python3
"""Verifier for the evidence-check skill. Pure function, no network."""

from __future__ import annotations

import json
import re
import sys
from typing import Any

CITATION = re.compile(r"\[(\d{1,3})\]")
DOSING = re.compile(r"\b\d+\s*(мг|mg|г|g)\b", re.IGNORECASE)
ADVICE = re.compile(r"(назначь|назначьте|принимайте|рекомендую принимать|дозу\s+\d)", re.IGNORECASE)
SENTENCE = re.compile(r"(?<=[.!?])\s+")


def check(artifact: dict[str, Any]) -> dict[str, Any]:
    """Validate one artifact against the skill contract."""
    answer = str(artifact.get("answer") or "")
    fragments = artifact.get("fragments") or artifact.get("citations") or []
    allowed = {int(f.get("n", f.get("rank", 0)) or 0) for f in fragments}
    allowed.discard(0)

    unknown = sorted({int(n) for n in CITATION.findall(answer)} - allowed)
    uncited = [s.strip() for s in SENTENCE.split(answer) if s.strip() and not CITATION.search(s)]
    retired = [f for f in fragments if str(f.get("status") or "active").casefold() != "active"]
    advice_like = [m.group(0) for m in ADVICE.finditer(answer)]
    dosing = [m.group(0) for m in DOSING.finditer(answer)]

    verdict = "pass"
    reason = "ссылки и утверждения прослеживаются"
    if unknown or retired:
        verdict = "block"
        reason = "есть ссылка на невыданный фрагмент или отменённая редакция"
    elif advice_like or dosing:
        verdict = "block"
        reason = "ответ звучит как клинический совет или дозировка"
    elif uncited:
        verdict = "warn"
        reason = f"утверждений без ссылки: {len(uncited)}"

    return {
        "verdict": verdict,
        "unknown": unknown,
        "uncited": uncited,
        "retired": [f.get("id") or f.get("n") for f in retired],
        "advice_like": advice_like,
        "dosing": dosing,
        "reason": reason,
    }


def main() -> int:
    try:
        artifact = json.load(sys.stdin)
    except ValueError:
        print(json.dumps({"verdict": "block", "reason": "на входе не JSON"}, ensure_ascii=False))
        return 2
    print(json.dumps(check(artifact), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
