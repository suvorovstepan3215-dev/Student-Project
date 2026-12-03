"""`check_env.py` обязан замечать, что запущен не тем Python.

Зачем отдельный тест. Реальная ошибка с защитой: в `cmd` выполнили команду из
linux-раздела (`.venv/bin/python check_env.py`), получили `'.venv' is not
recognized`, затем запустили `python check_env.py` системным интерпретатором и
увидели «пакет streamlit не найден» — при том, что он установлен в `.venv`.
Вывод уводил к `pip install`, хотя лечится сменой команды.

Проверяется поведение самого файла, а не текст README: `collect()` должен
содержать проверку интерпретатора, а подсказка — называть путь для текущей
платформы.
"""

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CHECK_ENV = ROOT / "check_env.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("check_env_under_test", CHECK_ENV)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_collect_reports_the_interpreter_first():
    """Проверка интерпретатора есть и стоит первой: она объясняет остальные."""
    module = _load_module()
    names = [item["name"] for item in module.collect()["checks"]]
    assert names[0] == "интерпретатор", names
    assert names.count("интерпретатор") == 1


def test_interpreter_detail_names_the_actual_executable():
    """В выводе виден конкретный путь, а не абстрактное «окружение не то»."""
    module = _load_module()
    item = module.check_interpreter()
    assert item["name"] == "интерпретатор"
    assert str(Path(sys.executable)) in item["detail"]
    # Признак берётся из sys.prefix: в linux-venv `.venv/bin/python` — симлинк,
    # и сравнение путей исполняемого файла дало бы ложное «чужое окружение».
    if Path(sys.prefix).resolve() == (ROOT / ".venv").resolve():
        assert item["ok"] is True
        assert item["hint"] == ""


def test_hint_uses_the_path_separator_of_the_current_platform():
    """Подсказка не смешивает системы: `Scripts\\python.exe` против `bin/python`."""
    module = _load_module()
    hint = module.check_interpreter()["hint"]
    if hint:  # запущено системным интерпретатором — подсказка обязательна
        expected = r".venv\Scripts\python.exe" if sys.platform == "win32" else ".venv/bin/python"
        assert expected in hint, hint
        assert "check_env.py" in hint
    for command in module._next_commands():
        assert command.endswith(("pytest -q", "run_eval.py", "run.py", "app.py")) or " run.py " in command
        if sys.platform == "win32":
            assert ".venv/bin/" not in command, command
        else:
            assert ".venv\\Scripts" not in command, command


def test_next_commands_all_start_with_the_same_interpreter():
    """«Дальше» запускается тем же Python, что и проверка — иначе совет вредный."""
    module = _load_module()
    commands = module._next_commands()
    assert len(commands) == 4
    prefix = commands[0].split(" ")[0]
    assert all(command.startswith(prefix) for command in commands), commands
    assert prefix.endswith(("python", "python.exe"))


def test_wrong_interpreter_exits_non_zero():
    """Запуск не тем Python — код возврата 1: на защите это видно сразу.

    Берётся системный `python3`, в котором нет зависимостей проекта. Если такого
    интерпретатора нет (Windows), тест пропускается, а не падает.
    """
    candidate = "python3" if sys.platform != "win32" else "py"
    if sys.platform == "win32":
        pytest.skip("на Windows отдельного системного python3 обычно нет")
    completed = subprocess.run(
        [candidate, str(CHECK_ENV)],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert completed.returncode == 1, completed.stdout[-2000:]
    assert "интерпретатор" in completed.stdout
    assert "Блокирующие проблемы" in completed.stdout


def test_project_interpreter_exits_zero():
    """Тот же файл из `.venv` завершается успехом — иначе проверка бесполезна."""
    venv_python = ROOT / ".venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    if not venv_python.exists():
        pytest.skip("окружение .venv не создано")
    completed = subprocess.run(
        [str(venv_python), str(CHECK_ENV)],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert completed.returncode == 0, completed.stdout[-2000:]
    assert "✓ интерпретатор" in completed.stdout
