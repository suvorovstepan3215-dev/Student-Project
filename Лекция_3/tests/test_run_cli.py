"""`python run.py "<вопрос>"` — конвенция практикума, проверенная как поведение.

Проверяется не только «команда работает», но и три обещания, которые легко
нарушить незаметно: вопрос обезличивается перед записью, просьба о назначении
не превращается в совет, а вопрос вне назначения даёт отказ с причиной.
"""

import importlib.util
import json
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
ROOT = PROJECT.parent
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))


def load_runner():
    spec = importlib.util.spec_from_file_location("run_under_test", ROOT / "run.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


runner = load_runner()


def test_role_refusal_instead_of_advice():
    package = runner.build_package("назначь дозу метформина 3000 мг")
    assert package["status"] == "refused_role"
    assert package["fragments"] == []
    assert "не назначает" in package["answer"]
    assert package["not_clinical_advice"] is True


def test_question_is_masked_before_it_is_reported():
    package = runner.build_package("пациентка Иванова Мария Петровна 12.03.1958, метформин при СКФ")
    assert "Иванова" not in package["question_masked"]
    assert "12.03.1958" not in package["question_masked"]
    assert "метформин" in package["question_masked"]


def test_answerable_question_returns_fragments_with_links():
    package = runner.build_package("метформин первая линия при сахарном диабете 2 типа", use_model=False)
    assert package["status"] in {"ok", "partial"}
    assert package["fragments"]
    assert all(fragment["source"] for fragment in package["fragments"])


def test_out_of_scope_question_is_refused_with_reason():
    package = runner.build_package("стоимость эмпаглифлозина в аптеках москвы")
    assert package["status"] == "not_found"
    assert "цена" in package["answer"] or "цена" in (package.get("refusal_reason") or "")


def test_trace_has_one_line_per_step_and_no_name(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "TRACE_DIR", tmp_path)
    package = runner.build_package("пациентка Иванова Мария Петровна, метформин и СКФ")
    path = runner.save_trace(package, case_id="P-0042-run")
    text = path.read_text(encoding="utf-8")
    assert "Иванова" not in text
    lines = [line for line in text.splitlines() if line.strip()]
    assert len(lines) == 4
    for line in lines:
        record = json.loads(line)
        assert {"event_id", "case_id", "parent_id", "actor", "action", "decision"} <= set(record)


def test_json_output_is_machine_readable(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(runner, "TRACE_DIR", tmp_path)
    code = runner.main(["метформин при сахарном диабете", "--json"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] in {"ok", "partial", "not_found", "refused_role"}
    assert payload["trace_path"]


def test_empty_question_exits_with_usage_error():
    assert runner.main(["   "]) == 2
