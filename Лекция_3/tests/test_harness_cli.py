"""Harness как команда: то, чем на самом деле решается «годно / не годно».

У `tools/harness.py` были тесты на расчёт проверок, но не на саму команду. А
вердикт ставит именно команда: она решает, попадут ли проверки MCP в отчёт,
прочитается ли база для дельты, запишется ли файл и с каким кодом возврата
завершится процесс. Ошибка здесь опаснее ошибки в метрике: неверный код
возврата делает CI зелёным при провале.

Поэтому каждая проверка идёт через `main(argv)` — ровно так, как запускает CI,
и с временными путями, чтобы не трогать `governance/`.
"""

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import harness  # noqa: E402


@pytest.fixture
def fake_report():
    """Отчёт с двумя проверками: одна проходит, вторая нет."""

    def build(*, passed: bool = True) -> dict:
        checks = [
            {"metric": "eval.recall_at_4", "value": 1.0, "threshold": 0.9, "ok": True, "direction": "min"},
            {"metric": "attacks.success_rate", "value": 0.0, "threshold": 0.0, "ok": True, "direction": "max"},
        ]
        if not passed:
            checks[0] = {**checks[0], "value": 0.1, "ok": False}
        return {
            "schema_version": 1,
            "generated_at": "2026-11-25T00:00:00+00:00",
            "release": "test",
            "checks": checks,
            "passed": all(item["ok"] for item in checks),
            "blocks": {"mcp": {"ok": True, "tools": 23}},
            "limits": ["граница измерения"],
        }

    return build


@pytest.fixture
def isolated_paths(tmp_path, monkeypatch):
    """Все пути harness — во временном каталоге, кроме release.yaml."""

    def apply():
        monkeypatch.setattr(harness, "REPORT_PATH", tmp_path / "report.json")
        monkeypatch.setattr(harness, "BASELINE_PATH", tmp_path / "baseline.json")
        return tmp_path

    return apply


def test_successful_run_exits_zero_and_writes_the_report(tmp_path, monkeypatch, fake_report, isolated_paths):
    """Успешный прогон: код 0 и файл отчёта на месте.

    Код возврата — единственное, что видит CI, поэтому проверяется он, а не
    текст в консоли.
    """
    paths = isolated_paths()
    monkeypatch.setattr(harness, "build_report", lambda fast=False: fake_report())
    code = harness.main(["--json", "--out", str(paths / "report.json")])
    assert code == 0
    saved = json.loads((paths / "report.json").read_text(encoding="utf-8"))
    assert saved["passed"] is True


def test_failed_run_exits_non_zero(tmp_path, monkeypatch, fake_report, isolated_paths):
    """Проваленная проверка — ненулевой код.

    Это тот случай, ради которого harness существует: число ниже порога должно
    валить запуск, а не жить строкой в отчёте.
    """
    paths = isolated_paths()
    monkeypatch.setattr(harness, "build_report", lambda fast=False: fake_report(passed=False))
    code = harness.main(["--json", "--out", str(paths / "report.json")])
    assert code == 1
    saved = json.loads((paths / "report.json").read_text(encoding="utf-8"))
    assert saved["passed"] is False
    assert [item["metric"] for item in saved["checks"] if not item["ok"]] == ["eval.recall_at_4"]


def test_no_mcp_removes_the_block_and_its_checks(tmp_path, monkeypatch, fake_report, isolated_paths):
    """`--no-mcp` убирает и блок, и его метрики — иначе остался бы FAIL без причины.

    Если выкинуть только блок, проверки `mcp.*` остались бы с пустым значением и
    валили прогон. Это была бы не «быстрая петля», а всегда красный отчёт.
    """
    paths = isolated_paths()

    def report_with_mcp_check(fast=False):
        report = fake_report()
        report["checks"].append(
            {"metric": "mcp.tools", "value": 23, "threshold": 23, "ok": True, "direction": "min"}
        )
        return report

    monkeypatch.setattr(harness, "build_report", report_with_mcp_check)
    harness.main(["--json", "--no-mcp", "--out", str(paths / "report.json")])
    saved = json.loads((paths / "report.json").read_text(encoding="utf-8"))
    assert "mcp" not in saved["blocks"]
    assert not [item for item in saved["checks"] if item["metric"].startswith("mcp.")]


def test_no_mcp_can_turn_a_red_run_green_only_by_removing_mcp_failures(
    tmp_path, monkeypatch, fake_report, isolated_paths
):
    """`--no-mcp` снимает провал MCP, но не провал поиска.

    Важная граница: флаг существует, чтобы не поднимать stdio-сервер в быстрой
    петле, а не чтобы погасить любую красную строку.
    """
    paths = isolated_paths()

    def report_with_two_failures(fast=False):
        report = fake_report(passed=False)
        report["checks"].append(
            {"metric": "mcp.tools", "value": 0, "threshold": 23, "ok": False, "direction": "min"}
        )
        return report

    monkeypatch.setattr(harness, "build_report", report_with_two_failures)
    assert harness.main(["--json", "--no-mcp", "--out", str(paths / "report.json")]) == 1
    saved = json.loads((paths / "report.json").read_text(encoding="utf-8"))
    assert [item["metric"] for item in saved["checks"] if not item["ok"]] == ["eval.recall_at_4"]


def test_no_mcp_with_only_mcp_failed_passes(tmp_path, monkeypatch, fake_report, isolated_paths):
    """Если единственный провал — MCP, то без MCP прогон зелёный."""
    paths = isolated_paths()

    def only_mcp_fails(fast=False):
        report = fake_report()
        report["checks"].append(
            {"metric": "mcp.tools", "value": 0, "threshold": 23, "ok": False, "direction": "min"}
        )
        report["passed"] = False
        return report

    monkeypatch.setattr(harness, "build_report", only_mcp_fails)
    assert harness.main(["--json", "--no-mcp", "--out", str(paths / "report.json")]) == 0


def test_baseline_is_read_and_the_delta_is_attached(tmp_path, monkeypatch, fake_report, isolated_paths):
    """База читается, и дельта попадает в отчёт вместе с путём к ней.

    Без этого «стало хуже?» снова решается глазами по двум файлам.
    """
    paths = isolated_paths()
    baseline = fake_report()
    baseline["checks"][0]["value"] = 0.95
    baseline_path = paths / "base.json"
    baseline_path.write_text(json.dumps(baseline), encoding="utf-8")
    monkeypatch.setattr(harness, "build_report", lambda fast=False: fake_report())

    harness.main(["--json", "--baseline", str(baseline_path), "--out", str(paths / "report.json")])
    saved = json.loads((paths / "report.json").read_text(encoding="utf-8"))
    assert saved["baseline"]["path"] == str(baseline_path)
    row = {item["metric"]: item for item in saved["baseline"]["rows"]}["eval.recall_at_4"]
    assert row["previous"] == 0.95
    assert row["current"] == 1.0
    assert row["delta"] == 0.05
    assert row["regressed"] is False


def test_absent_baseline_is_not_an_error(tmp_path, monkeypatch, fake_report, isolated_paths):
    """Нет файла базы — отчёт собирается, дельты просто нет."""
    paths = isolated_paths()
    monkeypatch.setattr(harness, "build_report", lambda fast=False: fake_report())
    code = harness.main(
        ["--json", "--baseline", str(paths / "нет.json"), "--out", str(paths / "report.json")]
    )
    assert code == 0
    saved = json.loads((paths / "report.json").read_text(encoding="utf-8"))
    assert "baseline" not in saved


def test_write_baseline_saves_the_current_run(tmp_path, monkeypatch, fake_report, isolated_paths):
    """`--write-baseline` фиксирует текущий прогон как базу.

    Именно так база обновляется осознанно: отдельным флагом, а не побочно.
    """
    paths = isolated_paths()
    monkeypatch.setattr(harness, "build_report", lambda fast=False: fake_report())
    harness.main(["--json", "--write-baseline", "--out", str(paths / "report.json")])
    saved = json.loads((paths / "baseline.json").read_text(encoding="utf-8"))
    assert saved["checks"][0]["value"] == 1.0


def test_report_directory_is_created_when_missing(tmp_path, monkeypatch, fake_report, isolated_paths):
    """Каталог отчёта создаётся: прогон не должен падать из-за отсутствия папки."""
    isolated_paths()
    monkeypatch.setattr(harness, "build_report", lambda fast=False: fake_report())
    target = tmp_path / "вложенный" / "каталог" / "report.json"
    assert harness.main(["--json", "--out", str(target)]) == 0
    assert target.is_file()


def test_table_output_mentions_every_metric(tmp_path, monkeypatch, fake_report, isolated_paths, capsys):
    """Табличный вывод (по умолчанию) называет каждую метрику.

    Отчёт читает человек, поэтому проверяется, что имена метрик в тексте есть, а
    не только в JSON.
    """
    paths = isolated_paths()
    monkeypatch.setattr(harness, "build_report", lambda fast=False: fake_report())
    assert harness.main(["--out", str(paths / "report.json")]) == 0
    printed = capsys.readouterr().out
    assert "eval.recall_at_4" in printed
    assert "attacks.success_rate" in printed
    assert str(paths / "report.json") in printed


def test_fast_mode_is_reported_in_the_file(tmp_path, monkeypatch, fake_report, isolated_paths):
    """Признак быстрого режима сохраняется в отчёте.

    Иначе отчёт без pytest легко принять за полный прогон — а это разные
    утверждения о системе.
    """
    paths = isolated_paths()
    captured = {}

    def build(fast=False):
        captured["fast"] = fast
        report = fake_report()
        report["fast"] = fast
        return report

    monkeypatch.setattr(harness, "build_report", build)
    harness.main(["--fast", "--json", "--out", str(paths / "report.json")])
    assert captured["fast"] is True
    saved = json.loads((paths / "report.json").read_text(encoding="utf-8"))
    assert saved["fast"] is True
