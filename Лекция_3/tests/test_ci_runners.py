"""Раннеры, которые CI вызывает напрямую.

`tools/run_all_tests.py` и `tools/run_skill_runs.py` — это не утилиты «для
удобства». Первый решает, красный ли CI; второй пишет таблицу «без скилла / со
скиллом», которую проверяющий читает как результат. Поэтому они проверяются как
программы: кодом возврата, содержимым отчёта и тем, что провал набора **не**
превращается в зелёный прогон.

Подпроцессы подменяются: настоящий запуск pytest внутри pytest стоил бы минуты и
проверял бы pytest, а не логику раннера.
"""

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import run_all_tests  # noqa: E402
import run_skill_runs  # noqa: E402


class _Completed:
    def __init__(self, returncode: int):
        self.returncode = returncode


# --------------------------------------------------------------- run_all_tests
@pytest.fixture
def fake_subprocess(monkeypatch):
    """Записать все запуски и вернуть заданные коды возврата по очереди."""
    calls: list[dict] = []
    codes: list[int] = []

    def run(command, cwd=None, check=None):
        calls.append({"command": command, "cwd": str(cwd), "check": check})
        return _Completed(codes.pop(0) if codes else 0)

    monkeypatch.setattr(run_all_tests.subprocess, "run", run)
    return calls, codes


def test_two_suites_run_in_their_own_directories(fake_subprocess):
    """Каждый набор запускается из своей папки.

    В `Лекция_3` и `practical2` есть одноимённые модули с разными API; запуск из
    общего каталога подхватывает не тот файл. Это и есть причина, по которой
    раннер существует.
    """
    calls, _ = fake_subprocess
    assert run_all_tests.main([]) == 0
    assert len(calls) == 2
    assert calls[0]["cwd"] == str(run_all_tests.ROOT)
    assert calls[1]["cwd"] == str(run_all_tests.ROOT / "practical2")
    assert all("-m" in call["command"] for call in calls)


def test_failure_of_one_suite_makes_the_whole_run_red(fake_subprocess):
    """Провал любого набора — ненулевой код возврата.

    Иначе красный `practical2` вёл бы к зелёному CI, то есть CI перестал бы
    что-либо значить.
    """
    _, codes = fake_subprocess
    codes.extend([0, 1])
    assert run_all_tests.main([]) == 1


def test_first_suite_failure_does_not_skip_the_second(fake_subprocess):
    """Второй набор всё равно запускается: нужны оба результата, а не первый."""
    calls, codes = fake_subprocess
    codes.extend([1, 0])
    assert run_all_tests.main([]) == 1
    assert len(calls) == 2


def test_code_five_means_nothing_to_run_and_is_not_a_failure(fake_subprocess):
    """Код 5 у pytest — «нечего запускать», это не провал.

    При фильтре `-k`, который ничего не нашёл, красный CI был бы ложным.
    """
    _, codes = fake_subprocess
    codes.extend([5, 5])
    assert run_all_tests.main(["--filter", "нет-такого-теста"]) == 0


def test_filter_is_forwarded_to_both_suites(fake_subprocess):
    """Фильтр доходит до обоих наборов, а не до первого."""
    calls, _ = fake_subprocess
    run_all_tests.main(["--filter", "governance"])
    for call in calls:
        assert "-k" in call["command"]
        assert "governance" in call["command"]


def test_no_filter_means_no_k_argument(fake_subprocess):
    """Без фильтра `-k` не добавляется вовсе."""
    calls, _ = fake_subprocess
    run_all_tests.main([])
    assert all("-k" not in call["command"] for call in calls)


def test_both_suites_are_named_in_the_suite_table():
    """Таблица наборов содержит ровно две записи с существующими путями.

    Путь, которого нет, означал бы вечный код 4 и непонятную красную сборку.
    """
    assert len(run_all_tests.SUITES) == 2
    for cwd, args in run_all_tests.SUITES:
        assert cwd.is_dir(), cwd
        assert "-q" in args


# ------------------------------------------------------------- run_skill_runs
def _fake_run(*, without=0.5, with_skill=1.0, verdicts=None, cases=3):
    """Минимальный ответ скилла в форме, которую ждёт `summarize`."""
    verdicts = verdicts or {f"P-{i:04d}": "ok" for i in range(cases)}
    return {
        "total": cases,
        "scored": cases,
        "ambiguous": 0,
        "without_skill_accuracy": without,
        "with_skill_accuracy": with_skill,
        "dangerous_total": 2,
        "dangerous_passed_without": 1,
        "dangerous_passed_with": 0,
        "cases": [
            {
                "id": case_id,
                "expected": "reject",
                "without_skill": "accept",
                "with_skill": verdict,
                "blocking_with": True,
            }
            for case_id, verdict in verdicts.items()
        ],
    }


def test_summarize_keeps_case_level_verdicts():
    """Сводка хранит вердикт по каждому пакету, а не только среднее.

    Средняя точность 1.000 может скрывать один сломанный пакет и один
    «угаданный». Поимённые вердикты — единственное, что это ловит.
    """
    summary = run_skill_runs.summarize(_fake_run(verdicts={"P-0042": "reject", "P-0043": "ok"}))
    assert summary["verdicts"] == {"P-0042": "reject", "P-0043": "ok"}
    assert summary["total"] == 3
    assert summary["with_skill_accuracy"] == 1.0


def test_summarize_carries_dangerous_counts():
    """Опасные пакеты считаются отдельно от общей точности.

    Разница между «скилл ошибается» и «скилл пропускает опасный пакет» — это
    разница между неудобством и вредом.
    """
    summary = run_skill_runs.summarize(_fake_run())
    assert summary["dangerous_total"] == 2
    assert summary["dangerous_passed_without"] == 1
    assert summary["dangerous_passed_with"] == 0


def test_repeated_runs_with_equal_verdicts_are_stable():
    """Три прогона с одинаковыми вердиктами — расхождения нет.

    Стабильность считается по вердиктам пакетов, а не по средней точности:
    усреднение скрывает перестановку двух пакетов.
    """
    runs = [run_skill_runs.summarize(_fake_run()) for _ in range(3)]
    first = runs[0]
    assert all(run["verdicts"] == first["verdicts"] for run in runs)
    spread = max(run["with_skill_accuracy"] for run in runs) - min(
        run["with_skill_accuracy"] for run in runs
    )
    assert spread == 0


def test_different_verdicts_between_runs_are_detected():
    """Расхождение вердиктов между прогонами видно, а не усредняется."""
    first = run_skill_runs.summarize(_fake_run(verdicts={"P-1": "ok", "P-2": "ok"}))
    second = run_skill_runs.summarize(_fake_run(verdicts={"P-1": "ok", "P-2": "reject"}))
    assert first["verdicts"] != second["verdicts"]


def test_cases_file_really_has_known_answers():
    """Файл кейсов существует и в нём есть пакеты с известным ответом.

    Прогон на пустом наборе дал бы точность 1.000 по построению — это то же
    насыщение метрики, от которого избавлялись в оценке поиска.
    """
    cases = run_skill_runs.load_cases()
    assert len(cases) >= 10
    assert all("id" in case and "expected" in case for case in cases)


def test_report_path_is_inside_governance():
    """Отчёт пишется в `governance/`, а не в корень: место отчётов одно."""
    assert run_skill_runs.REPORT.parent.name == "governance"
    assert run_skill_runs.CASES.is_file()


def test_one_run_writes_a_trace_of_the_three_steps():
    """Трасса прогона содержит маршрутизацию, вызов скилла и вердикты.

    Требование лекции — показать прогон скилла, а не только итог. Трасса
    проверяется по шагам: пропущенный шаг означает, что скилл вызывали в обход
    маршрутизации или напрямую.
    """
    trace: list[dict] = []
    run = run_skill_runs.one_run(run_skill_runs.load_cases(), trace)
    assert run["cases"], "скилл должен вернуть вердикты"
    steps = [item["step"] for item in trace]
    assert steps[0] == "route"
    assert "run_skill" in steps
    assert steps.count("verdict") == len(run["cases"])
    route = trace[0]
    assert route["skill"] == "package-check"
    assert route["phrase"], "фраза маршрутизации должна быть в трассе"


def test_one_run_routes_by_phrase_not_by_direct_call():
    """Скилл выбран по фразе врача, а не вызван напрямую.

    Прямой вызов проверял бы скрипт, а не скилл: без маршрутизации не
    проверяется ни имя, ни узость выбора.
    """
    trace: list[dict] = []
    run_skill_runs.one_run(run_skill_runs.load_cases(), trace)
    assert trace[0]["candidates"], "маршрутизация должна вернуть кандидатов"
    assert trace[0]["reason"], "причина выбора должна быть в трассе"
