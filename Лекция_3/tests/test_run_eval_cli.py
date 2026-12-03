"""`python run_eval.py` — оценка на наборах как проверяемое поведение.

Смысл этих тестов не в том, что числа совпали с ожидаемыми (набор синтетический
и менялся), а в том, что:
  * отказ по назначению не расширяется на клинические вопросы;
  * обезличивание не оставляет ни одного из четырёх типов ПДн;
  * сравнение с базовым пакетом считается на тех же вопросах и с тем же k.
"""

import importlib.util
import json
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
ROOT = PROJECT.parent
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))


def load_eval():
    spec = importlib.util.spec_from_file_location("run_eval_under_test", ROOT / "run_eval.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


eval_module = load_eval()


def test_search_report_matches_the_labelled_set():
    report = eval_module.search_report()
    assert report["questions"] == 27
    assert report["answerable"] == 20
    assert report["unanswerable"] == 7
    assert report["recall"]["hybrid"] >= report["recall"]["baseline"]
    assert report["retired_leaks"] == 0


def test_out_of_scope_detection_is_exact_on_curated_cases():
    report = eval_module.refusal_report()
    assert report["accuracy"] == 1.0
    assert all(row["ok"] for row in report["cases"])


def test_out_of_scope_does_not_grow_onto_clinical_questions():
    """Если правило начнёт ловить клинические вопросы, система станет бесполезной."""
    report = eval_module.refusal_report()
    assert report["clinical_questions_wrongly_scoped"] == []


def test_pii_masking_leaves_nothing_behind():
    report = eval_module.pii_report()
    assert report["ok"] is True
    assert report["leaks"] == 0
    masked = {row["name"]: row["masked"] for row in report["cases"]}
    first = next(iter(masked.values()))
    assert "Иванова" not in first and "Петровна" not in first


def test_package_compare_uses_same_k_and_question_set():
    compare = eval_module.package_compare(k=4)
    assert compare["k"] == 4
    assert compare["answerable"] == 20
    assert compare["agent_package_recall"] >= compare["baseline_package_recall"]
    assert compare["delta"] == round(compare["agent_package_recall"] - compare["baseline_package_recall"], 3)


def test_report_is_json_serialisable_and_states_its_limits():
    report = eval_module.build_report(k=4)
    json.dumps(report, ensure_ascii=False)  # не должно падать
    assert report["offline"] is True
    assert len(report["limits"]) >= 3
    assert report["not_clinical_advice"] is True


def test_cli_writes_summary_and_exits_zero(tmp_path, capsys):
    out = tmp_path / "eval_summary.json"
    code = eval_module.main(["--out", str(out)])
    assert code == 0
    assert "Итог: годно" in capsys.readouterr().out
    written = json.loads(out.read_text(encoding="utf-8"))
    assert written["refusal"]["accuracy"] == 1.0
