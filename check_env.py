"""Проверка окружения: что есть, чего не хватает и что делать дальше.

Зачем отдельный файл, если есть README. Потому что первая минута на чужой машине
— это «python run.py» и ModuleNotFoundError. `check_env.py` отвечает на четыре
вопроса по порядку и не требует сети:

1. Тот ли Python (3.11+) и стоят ли зависимости;
2. Куда смотрит модель и разрешена ли она политикой (локально — да, облако — только
   по явному флагу);
3. Есть ли данные: каталог, набор оценки, база, трассы;
4. Можно ли запускать тесты без сети и без модели;
5. Тот ли это Python: запущен ли `check_env.py` из `.venv`, а не системным.

Код возврата: 0 — можно работать, 1 — есть блокирующая проблема. Молча
«предупредить и продолжить» здесь нельзя: на защите первым делом запускают
именно этот файл.

    python check_env.py
    python check_env.py --json
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "Лекция_3"))

PACKAGES = [
    ("requests", "http"),
    ("bs4", "beautifulsoup4"),
    ("yaml", "pyyaml"),
    ("numpy", "numpy"),
    ("streamlit", "streamlit"),
    ("mcp", "mcp"),
]
OPTIONAL = [("sumy", "sumy"), ("pytest", "pytest"), ("jsonschema", "jsonschema")]


def check_python() -> dict[str, Any]:
    ok = sys.version_info >= (3, 11)
    return {
        "name": "Python",
        "ok": ok,
        "detail": f"{sys.version.split()[0]} (нужен 3.11+)",
        "hint": "" if ok else "Установите Python 3.11 или новее.",
    }


def check_packages() -> list[dict[str, Any]]:
    results = []
    for module, package in PACKAGES:
        found = importlib.util.find_spec(module) is not None
        results.append(
            {
                "name": f"пакет {package}",
                "ok": found,
                "detail": "установлен" if found else "не найден",
                "hint": "" if found else f"pip install -r requirements.txt  ({package})",
            }
        )
    for module, package in OPTIONAL:
        found = importlib.util.find_spec(module) is not None
        results.append(
            {
                "name": f"пакет {package} (необязательный)",
                "ok": True,
                "detail": "установлен" if found else "не найден — часть проверок будет пропущена",
                "hint": "" if found else f"pip install -r Лекция_3/requirements-dev.txt  ({package})",
            }
        )
    return results


def check_model() -> dict[str, Any]:
    """Адрес модели и разрешение. Главное правило курса: по умолчанию — локально."""
    try:
        import llm_client
    except Exception as exc:  # noqa: BLE001 - отсутствие модуля это и есть результат проверки
        return {
            "name": "модель",
            "ok": False,
            "detail": f"llm_client не импортируется: {type(exc).__name__}",
            "hint": "Запускайте из корня репозитория: python check_env.py",
        }
    # Конвенция практикума: P0042_BASE_URL / P0042_MODEL. Поддерживаются оба
    # имени, чтобы команда не переучивалась, а старые настройки не ломались.
    session = {}
    if os.getenv("P0042_BASE_URL"):
        session["base_url"] = os.environ["P0042_BASE_URL"]
    if os.getenv("P0042_MODEL"):
        session["model"] = os.environ["P0042_MODEL"]
    try:
        config = llm_client.resolve_llm_config(session)
    except Exception as exc:  # noqa: BLE001 - «модель не настроена» это нормальный ответ
        return {
            "name": "модель",
            "ok": True,  # отсутствие модели — не ошибка: система работает без неё
            "detail": f"не настроена ({type(exc).__name__}). Поиск и проверка цитат работают без неё.",
            "hint": (
                "Для ответов модели поднимите Ollama/vLLM/llama.cpp и задайте "
                "P0042_BASE_URL=http://localhost:11434/v1, P0042_MODEL=qwen2.5:7b"
            ),
            "provider": "none",
            "base_url": "",
            "local": False,
            "allow_remote": False,
            "model": "",
        }
    base_url = str(config.get("base_url") or "")
    local = bool(config.get("in_perimeter"))
    return {
        "name": "модель",
        "ok": True,
        "detail": f"{config.get('family')} → {base_url} "
        f"({'локально, данные не покидают контур' if local else 'вне контура — нужно явное разрешение врача'})",
        "hint": "" if local else "Для правила курса используйте локальный адрес: http://localhost:11434/v1",
        "provider": config.get("family"),
        "base_url": base_url,
        "local": local,
        "allow_remote": bool(config.get("allow_remote")),
        "model": config.get("model") or "",
    }


def _project_python() -> str:
    """Путь к Python окружения в синтаксисе текущей системы."""
    return r".venv\Scripts\python.exe" if sys.platform == "win32" else ".venv/bin/python"


def check_interpreter() -> dict[str, Any]:
    """Тот ли Python запущен: из `.venv` репозитория, а не системный.

    Зачем отдельная проверка. `'.venv' is not recognized` в `cmd` и
    `ModuleNotFoundError: streamlit` — это одна и та же ошибка: человек
    запускает не тот интерпретатор. Сообщение «пакет не установлен» уводит к
    `pip install`, хотя зависимости уже стоят в окружении, а команда взята не
    та. Поэтому сначала отвечаем на вопрос «кто я», а уже потом «чего нет».

    Блокирует только сочетание: не окружение проекта **и** зависимостей не
    хватает. В CI (`python check_env.py` системным Python из setup-python)
    зависимости стоят в системном интерпретаторе, и это законный запуск:
    валить сборку из-за отсутствия `.venv` там, где `.venv` и не нужен, —
    ложное срабатывание, а не строгость.
    """
    executable = Path(sys.executable)
    expected = (ROOT / ".venv").resolve()
    # Сравнивать надо sys.prefix, а не путь к исполняемому файлу: в linux-venv
    # `.venv/bin/python` — симлинк на системный, и resolve() уводит наружу.
    is_project_venv = expected.is_dir() and Path(sys.prefix).resolve() == expected
    inside_venv = sys.prefix != getattr(sys, "base_prefix", sys.prefix)
    python = _project_python()
    if is_project_venv:
        return {
            "name": "интерпретатор",
            "ok": True,
            "detail": f"окружение проекта: {executable}",
            "hint": "",
        }
    missing = [
        package for module, package in PACKAGES if importlib.util.find_spec(module) is None
    ]
    where = "системный Python" if not inside_venv else "чужое окружение"
    if not missing:
        return {
            "name": "интерпретатор",
            "ok": True,
            "detail": f"{where}: {executable} — зависимости на месте, можно работать",
            "hint": (
                f"В инструкции для проекта — {python} check_env.py; "
                "разница проявится, только если пакеты разойдутся"
            ),
        }
    return {
        "name": "интерпретатор",
        "ok": False,
        "detail": f"{where}: {executable} — и в нём нет пакетов: {', '.join(missing)}",
        "hint": (
            f"Запускайте из окружения проекта: {python} check_env.py — "
            "иначе проверка увидит не те пакеты, с которыми вы работаете"
        ),
    }


def check_data_files() -> list[dict[str, Any]]:
    """Данные и артефакты: без них запуск бессмысленен, но сеть не нужна."""
    targets = [
        ("каталог оценки", ROOT / "evalsets" / "retrieval_eval.json", True),
        ("демо-корпус", ROOT / "evalsets" / "demo_corpus.json", True),
        ("политика", ROOT / "governance" / "policy.yaml", True),
        ("политика harness", ROOT / "governance" / "harness_policy.yaml", True),
        ("набор атак", ROOT / "governance" / "attacks" / "attacks.json", True),
        ("трасса случая P-0042", ROOT / "governance" / "trace" / "P-0042-signed.jsonl", False),
        ("отчёт harness", ROOT / "governance" / "harness_report.json", False),
    ]
    results = []
    for label, path, required in targets:
        exists = path.exists()
        results.append(
            {
                "name": label,
                "ok": exists or not required,
                "detail": str(path.relative_to(ROOT)) + ("" if exists else " — нет"),
                "hint": "" if exists or not required else "Файл входит в репозиторий — проверьте клон.",
            }
        )
    return results


def check_tests() -> dict[str, Any]:
    tests = ROOT / "tests"
    lecture_tests = ROOT / "Лекция_3" / "tests"
    count = len(list(tests.glob("test_*.py"))) + len(list(lecture_tests.glob("test_*.py")))
    return {
        "name": "тесты",
        "ok": count > 0,
        "detail": f"{count} файлов тестов, сеть не требуется",
        "hint": "" if count else "Запуск: python -m pytest",
    }


def _next_commands() -> list[str]:
    """Команды «что дальше» в синтаксисе той системы, где их будут выполнять.

    README уже разводит `cmd` и Linux, а вывод `check_env` раньше всегда
    печатал `.venv/bin/python`-стиль. На Windows это давало ровно ту ошибку,
    из-за которой файл и запускают: `'.venv' is not recognized`.
    """
    python = _project_python()
    return [
        f'{python} run.py "метформин первая линия при сахарном диабете 2 типа"',
        f"{python} run_eval.py",
        f"{python} -m streamlit run app.py",
        f"{python} -m pytest -q",
    ]


def collect() -> dict[str, Any]:
    checks: list[dict[str, Any]] = [check_interpreter(), check_python(), *check_packages()]
    model = check_model()
    checks.append(model)
    checks.extend(check_data_files())
    checks.append(check_tests())
    blocking = [item for item in checks if not item["ok"]]
    return {
        "ok": not blocking,
        "checks": checks,
        "blocking": [item["name"] for item in blocking],
        "model": model,
        "next": _next_commands(),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Проверка окружения проекта")
    parser.add_argument("--json", action="store_true", help="машинно-читаемый вывод")
    args = parser.parse_args(argv)

    report = collect()
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["ok"] else 1

    print("Проверка окружения\n")
    for item in report["checks"]:
        mark = "✓" if item["ok"] else "✗"
        print(f"  {mark} {item['name']}: {item['detail']}")
        if item["hint"]:
            print(f"      → {item['hint']}")
    if report["ok"]:
        print("\nОкружение готово. Дальше:")
    else:
        print(f"\nБлокирующие проблемы: {', '.join(report['blocking'])}")
        print("Что можно сделать без них:")
    for command in report["next"]:
        print(f"  {command}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
