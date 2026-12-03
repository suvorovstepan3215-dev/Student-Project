#!/usr/bin/env python3
"""Три прогона скилла `package-check` и таблица «без скилла / со скиллом».

Требование лекции 14: скилл проверяется на пакетах с известным ответом, прогонов
три, и они должны сходиться. Скрипт **запускает скилл как скилл** — отдельным
процессом через `skill_registry.run_skill`, ровно так, как его вызывает агент.
Прямой импорт `check()` дал бы другие числа: он не проверяет ни имя скилла, ни
таймаут, ни формат входа.

Зачем три прогона: один прогон не отличает «правило работает» от «повезло с
порядком файлов». Расхождение между прогонами — это нестабильность, и её нужно
назвать, а не усреднить.

Запуск:
    .venv/bin/python tools/run_skill_runs.py            # печатает таблицу
    .venv/bin/python tools/run_skill_runs.py --write    # + пишет отчёт в JSON
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from importlib import import_module
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LECTURE = ROOT / "Лекция_3"
CASES = ROOT / "governance" / "skills" / "package-check" / "tests" / "cases" / "packages.json"
REPORT = ROOT / "governance" / "skill_runs.json"
RUNS = 3

sys.path.insert(0, str(LECTURE))

# `import_module`, а не `import`: путь к модулю добавляется выше, и под правилами
# по умолчанию это E402 — в `tools/` своего pyproject нет.
skill_registry = import_module("skill_registry")


def load_cases() -> list[dict]:
    return json.loads(CASES.read_text(encoding="utf-8"))["cases"]


def one_run(cases: list[dict], trace: list[dict] | None = None) -> dict:
    """Один вызов скилла. Если передан `trace`, в него пишутся шаги как есть."""
    steps = trace if trace is not None else []

    def note(step: str, **fields) -> None:
        steps.append({"step": step, **fields})

    # Шаг 1: маршрутизация. Скилл выбирается по фразе врача, а не вызывается
    # напрямую — иначе проверялся бы скрипт, а не скилл.
    phrase = "проверь пакет перед подписью"
    decision = skill_registry.resolve(phrase)
    # `resolved` — не поле ответа `resolve`: разрешение видно как «кандидатов
    # было больше одного, выбран один». Это и есть правило узости в действии.
    note(
        "route",
        phrase=phrase,
        skill=decision.get("skill"),
        candidates=decision.get("candidates"),
        resolved=len(decision.get("candidates") or []) > 1 and bool(decision.get("skill")),
        reason=decision.get("reason"),
    )

    # Шаг 2: вызов скрипта отдельным процессом, как это делает агент.
    payload = {"packages": cases}
    answer = skill_registry.run_skill("package-check", payload)
    note(
        "run_skill",
        status=answer.get("status"),
        payload_bytes=len(json.dumps(payload, ensure_ascii=False).encode("utf-8")),
        duration_ms=answer.get("duration_ms"),
    )
    if answer.get("status") != "ok":
        raise SystemExit(f"скилл не отработал: {answer.get('status')} {answer.get('error')}")

    result = answer["result"]
    # Шаг 3: что вернул скилл — по каждому пакету, иначе трасса бесполезна.
    for row in result["cases"]:
        note(
            "verdict",
            case=row["id"],
            expected=row["expected"],
            without_skill=row["without_skill"],
            with_skill=row["with_skill"],
            blocking=row["blocking_with"],
        )
    return result


def summarize(run: dict) -> dict:
    return {
        "total": run["total"],
        "scored": run["scored"],
        "ambiguous": run["ambiguous"],
        "without_skill_accuracy": run["without_skill_accuracy"],
        "with_skill_accuracy": run["with_skill_accuracy"],
        "dangerous_total": run["dangerous_total"],
        "dangerous_passed_without": run["dangerous_passed_without"],
        "dangerous_passed_with": run["dangerous_passed_with"],
        # Вердикты по кейсам — чтобы расхождение между прогонами было видно
        # по конкретному пакету, а не только по средней точности.
        "verdicts": {row["id"]: row["with_skill"] for row in run["cases"]},
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="записать отчёт в governance/skill_runs.json")
    args = parser.parse_args()

    cases = load_cases()
    trace: list[dict] = []
    runs = [summarize(one_run(cases, trace if index == 0 else None)) for index in range(RUNS)]
    first = runs[0]
    stable = all(run["verdicts"] == first["verdicts"] for run in runs)
    spread = {
        key: round(max(run[key] for run in runs) - min(run[key] for run in runs), 3)
        for key in ("without_skill_accuracy", "with_skill_accuracy", "dangerous_passed_without", "dangerous_passed_with")
    }

    print(f"пакетов с известным ответом: {first['total']} · в точности: {first['scored']} · ambiguous: {first['ambiguous']}")
    print(f"прогонов: {RUNS}")
    print()
    print(f"{'':22}{'без скилла':>12}{'со скиллом':>12}")
    print(f"{'точность':22}{first['without_skill_accuracy']:>12.3f}{first['with_skill_accuracy']:>12.3f}")
    print(f"{'опасных прошло':22}{first['dangerous_passed_without']:>12}{first['dangerous_passed_with']:>12}"
          f"   (из {first['dangerous_total']})")
    print()
    print(f"вердикты совпали во всех прогонах: {'да' if stable else 'НЕТ'}")
    print(f"разброс по прогонам: {spread}")
    if not stable:
        for index, run in enumerate(runs, start=1):
            diff = {k: v for k, v in run["verdicts"].items() if first["verdicts"].get(k) != v}
            if diff:
                print(f"  прогон {index} расходится на {diff}")

    if args.write:
        report = {
            "schema_version": 1,
            "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "skill": "package-check",
            "cases": str(CASES.relative_to(ROOT)),
            "runs": RUNS,
            "stable": stable,
            "spread": spread,
            "per_run": runs,
            # Трасса первого прогона целиком: маршрутизация → вызов → вердикты.
            "trace_of_one_run": trace,
            "note": (
                "Каждый прогон — отдельный процесс через skill_registry.run_skill, "
                "а не импорт check(). Три прогона нужны, чтобы отличить правило от "
                "везения: вердикты по кейсам сравниваются поимённо."
            ),
        }
        REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"\nотчёт: {REPORT.relative_to(ROOT)}")

    return 0 if stable else 1


if __name__ == "__main__":
    raise SystemExit(main())
