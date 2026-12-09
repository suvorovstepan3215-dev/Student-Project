r"""Локальная предварительная проверка справочника (не клиническая валидация).

Офлайн: только уже скачанные веса E5, временная БД, без внешней LLM. Данные
набора учебные; статус и ID — ожидаемые результаты, не медицинская истина.
Windows: .venv\Scripts\python.exe tools\eval_reference_smoke.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "Лекция_3"))
DATA = ROOT / "evalsets" / "reference_smoke.json"


def run_cases(cases: list[dict[str, Any]], answer: Callable[[str], dict[str, Any]]) -> list[dict[str, Any]]:
    rows = []
    for case in cases:
        result = answer(case["question"])
        hits = [hit["id"] for hit in result.get("hits", [])]
        passed = result.get("status") == case["expected_status"]
        if case.get("expected_reason"):
            passed = passed and result.get("stop_reason") == case["expected_reason"]
        if case.get("expected_hit"):
            passed = passed and case["expected_hit"] in hits
        rows.append({
            "id": case["id"], "category": case["category"], "question": case["question"],
            "expected_status": case["expected_status"], "actual_status": result.get("status"),
            "reason": result.get("stop_reason"), "best_similarity": result.get("max_similarity"),
            "hits": hits, "passed": passed,
        })
    return rows


def main() -> int:
    # Never start a network download while running the test suite.
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    import reference_chat as reference

    data = json.loads(DATA.read_text(encoding="utf-8"))
    try:
        with tempfile.TemporaryDirectory(prefix="reference-smoke-") as temp:
            db = Path(temp) / "reference.db"
            info = reference.build_index(path=db)
            rows = run_cases(data["cases"], lambda question: reference.answer(question, path=db))
    except Exception as exc:  # noqa: BLE001 — fail visibly, never replace E5.
        print(f"Не удалось выполнить проверку с E5: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    print("Предварительная проверка: веса E5 локально, без LLM; это не клиническая валидация.")
    print(f"Энкодер: {info['encoder']} · документов: {info['documents']} · порог: {reference.SIMILARITY_THRESHOLD}")
    for row in rows:
        print(f"{'OK' if row['passed'] else 'НЕ СОВПАЛО'} | {row['id']} | {row['category']} | "
              f"ожидалось {row['expected_status']}, получено {row['actual_status']} | "
              f"сходство {row['best_similarity']} | фрагменты {', '.join(row['hits']) or 'нет'}")
    print(f"Итого: {sum(row['passed'] for row in rows)}/{len(rows)}; просмотрите каждую ошибку вручную.")
    return 0 if all(row["passed"] for row in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
