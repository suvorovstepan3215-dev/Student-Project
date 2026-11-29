"""The evaluation must be offline, reproducible and honest about its baseline."""

import sys
from pathlib import Path

import pytest

PROJECT = Path(__file__).resolve().parents[1]
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

import eval_retrieval  # noqa: E402


@pytest.fixture(scope="module")
def report():
    return eval_retrieval.evaluate(k=4)


def test_dataset_exists_and_is_marked_synthetic():
    import json

    data = json.loads(eval_retrieval.DATASET.read_text(encoding="utf-8"))
    assert data["corpus"] and data["questions"]
    assert "Не клинические данные" in data["note"] or "синтетическ" in data["note"].lower()


def test_every_gold_chunk_exists_in_the_corpus(report):
    import json

    data = json.loads(eval_retrieval.DATASET.read_text(encoding="utf-8"))
    known = {str(item["identifier"]) for item in data["corpus"]}
    for question in data["questions"]:
        for gold in question["gold"]:
            assert gold.split("#")[0] in known, f"{question['id']}: эталон {gold} отсутствует в корпусе"


def test_hybrid_is_not_worse_than_baseline(report):
    assert report["not_worse_than_baseline"] is True
    assert report["arms"]["hybrid"]["recall"] >= report["arms"]["baseline"]["recall"]


def test_hybrid_beats_pure_lexical_on_this_set(report):
    assert report["arms"]["hybrid"]["recall"] >= report["arms"]["bm25"]["recall"]


def test_retired_edition_never_leaks_into_top_k(report):
    assert report["retired_filter_holds"] is True
    assert report["retired_leaks_top_k"] == 0


def test_report_is_serializable_and_deterministic():
    import json

    first = eval_retrieval.evaluate(k=4)
    second = eval_retrieval.evaluate(k=4)
    assert first == second, "оценка должна быть воспроизводимой"
    json.dumps(first)


def test_cli_json_mode(capsys):
    exit_code = eval_retrieval.main(["--json", "--k", "4"])
    assert exit_code == 0
    output = capsys.readouterr().out
    assert '"recall"' in output
    assert '"not_worse_than_baseline"' in output


def test_cli_writes_output_file(tmp_path):
    target = tmp_path / "eval_result.json"
    assert eval_retrieval.main(["--out", str(target), "--k", "4"]) == 0
    assert target.exists()
    assert '"arms"' in target.read_text(encoding="utf-8")
