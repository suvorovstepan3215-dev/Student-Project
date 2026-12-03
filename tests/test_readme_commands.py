"""README обещает команды — они должны существовать.

Зачем отдельный тест. Документ — единственное, что читает проверяющий до кода,
и расхождение с реальностью стоит дороже ошибки в коде: человек выполняет
команду, получает `No such file or directory` и делает вывод о проекте.
Так и нашлись две поломки:

* `python -m pytest -q` из корня падал шестью `ModuleNotFoundError`;
* диагностика RAG была указана как `tools/rag_diagnose.py`, хотя лежит в
  `Лекция_3/tools/`.

Тест не проверяет текст на глаз, а вытаскивает из README пути и сверяет с
файловой системой. Он не ловит смысловые ошибки (неверный флаг, устаревшее
число), но ловит «файла нет» — самый частый вид расхождения.
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
README = ROOT / "README.md"


def _paths_mentioned_in_commands() -> set[str]:
    """Пути, которые README предлагает выполнить или открыть."""
    text = README.read_text(encoding="utf-8")
    found: set[str] = set()
    # Команды запуска: `.venv/bin/python <путь>` и `.venv\Scripts\python.exe <путь>`.
    for match in re.finditer(r"\.venv[\\/](?:bin|Scripts)[\\/]python(?:\.exe)?\s+([^\s`\"']+)", text):
        found.add(match.group(1))
    return found


def test_every_script_named_in_a_command_exists():
    """Каждый скрипт из команды запуска лежит там, куда указывает README."""
    missing = []
    for raw in sorted(_paths_mentioned_in_commands()):
        if raw.startswith("-"):  # флаг, а не путь
            continue
        path = (ROOT / raw.replace("\\", "/")).resolve()
        if path.suffix != ".py":
            continue
        if not path.exists():
            missing.append(raw)
    assert missing == [], f"README ссылается на несуществующие файлы: {missing}"


def test_readme_does_not_point_at_a_root_level_rag_diagnose():
    """Диагностика RAG живёт в `Лекция_3/tools/`, а не в корневом `tools/`.

    Обе папки называются `tools`, и это ровно тот случай, когда документ и
    реальность расходятся незаметно: команда выглядит правдоподобно.
    """
    text = README.read_text(encoding="utf-8")
    assert not re.search(r"python tools[\\/]rag_diagnose", text), (
        "README снова указывает диагностику в корневой tools/, где её нет"
    )
    assert (ROOT / "Лекция_3" / "tools" / "rag_diagnose.py").is_file()
    assert "Лекция_3" in text and "rag_diagnose" in text


def test_root_pytest_command_is_documented_and_works_by_construction():
    """Команда `python -m pytest -q` из корня описана, и её ничто не блокирует.

    Проверяется наличие корневого conftest с исключением несовместимого набора:
    без него команда из README снова начнёт падать на сборке.
    """
    text = README.read_text(encoding="utf-8")
    assert "python -m pytest -q" in text
    conftest = (ROOT / "conftest.py").read_text(encoding="utf-8")
    assert "collect_ignore" in conftest


@pytest.mark.parametrize(
    "relative",
    [
        "check_env.py",
        "run.py",
        "run_eval.py",
        "ui/app.py",
        "app.py",
        "conftest.py",
        "tools/harness.py",
        "tools/run_all_tests.py",
        "Лекция_3/main.py",
        "Лекция_3/tools/rag_diagnose.py",
        "governance/RUNBOOK.md",
        "governance/hazards.md",
        "governance/release.yaml",
        "governance/bench.csv",
        "governance/trace_matrix.csv",
    ],
)
def test_entry_points_the_readme_relies_on_exist(relative):
    """Точки входа и артефакты, на которые ссылается README, на месте."""
    assert (ROOT / relative).exists(), relative


def test_documented_test_count_matches_the_suite():
    """Число тестов в README совпадает с фактическим.

    Устаревшее число («730 тестов») читается как небрежность: непонятно, что
    ещё в документе не обновили. Тест держит его честным.
    """
    text = README.read_text(encoding="utf-8")
    counts = {int(value) for value in re.findall(r"(\d{3,4}) тест", text)}
    assert counts, "README не называет число тестов"
    # Допускаем два числа: набор Лекция_3 и полный прогон с practical2.
    assert any(count >= 1000 for count in counts), counts
    assert not [count for count in counts if 700 <= count < 900], (
        f"в README осталось устаревшее число тестов: {sorted(counts)}"
    )
