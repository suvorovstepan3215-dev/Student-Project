"""Один прогон всех тестов проекта: два набора, два изолированных процесса.

Почему не `pytest` из корня. В `Лекция_3` и `practical2` есть одноимённые модули
(`mcp_client.py`, `mcp_service.py`) с разными API. Они импортируются как соседние
файлы, поэтому корректно работают только когда запускаются из своей папки.
Объединить их в один процесс нельзя без переименования, а переименование сломало
бы оба набора и историю импортов.

Поэтому здесь два подпроцесса с правильным рабочим каталогом. Это не обход
проблемы, а её честная формулировка: два независимых набора, один отчёт, и
падение любого из них даёт ненулевой код возврата.

Usage:
    python tools/run_all_tests.py
    python tools/run_all_tests.py -q -- -k governance
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# (рабочий каталог, аргументы pytest) — порядок и изоляция важнее краткости.
SUITES: list[tuple[Path, list[str]]] = [
    (ROOT, ["-q", "Лекция_3/tests", "tests"]),
    (ROOT / "practical2", ["-q"]),
]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run every test suite in its own process")
    parser.add_argument(
        "--filter",
        default="",
        help="подстрока имени теста (-k) для обоих наборов, например governance",
    )
    args = parser.parse_args(argv)

    failed: list[str] = []
    for cwd, base in SUITES:
        command = [sys.executable, "-m", "pytest", *base]
        if args.filter:
            command.extend(["-k", args.filter])
        label = cwd.name if cwd != ROOT else "Лекция_3 + tests"
        print(f"\n=== {label} ===", flush=True)
        completed = subprocess.run(command, cwd=str(cwd), check=False)
        # Код 5 — «нечего запускать»: при фильтре это нормальный результат, а не провал.
        if completed.returncode not in (0, 5):
            failed.append(label)

    if failed:
        print("\nПровалены наборы: " + ", ".join(failed), file=sys.stderr)
        return 1
    print("\nВсе наборы прошли.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
