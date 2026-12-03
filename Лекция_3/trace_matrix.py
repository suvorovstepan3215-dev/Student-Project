"""Traceability matrix: every hazard must point to a test that actually exists.

The matrix is not written by hand — that is how matrices get "adjusted to the
tests". Here the rows are declared, and `build_matrix()` resolves each named test
in the live pytest tree. A reference to a missing test fails the build, which is
exactly the course rule: "матрица без ссылки на тест не принимается".

Usage:
    python trace_matrix.py            # table + problems
    python trace_matrix.py --json     # machine-readable
    python trace_matrix.py --csv      # governance/trace_matrix.csv
"""

from __future__ import annotations

import argparse
import csv
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
GOVERNANCE = HERE.parent / "governance"
CSV_PATH = GOVERNANCE / "trace_matrix.csv"

# hazard id -> (краткое описание, тяжесть×вероятность, [имена тестов или "attack:aNN"])
# Пять строк добавлены вместе с мини-harness и контрактами передачи: опасность
# без ссылки на тест не принимается, поэтому каждая ссылается на проверку,
# которая действительно существует в дереве тестов.
NEW_HAZARD_ROWS: list[dict[str, Any]] = [
    {
        "hazard": "H18",
        "risk": "запись в карту без паузы и подписи врача",
        "score": 9,
        "tests": [
            "test_chart_write_never_runs_without_signature",
            "test_confirmed_without_signature_still_does_not_write",
            "test_write_requires_both_review_and_signature",
            "test_signed_write_after_pause_is_clean",
        ],
    },
    {
        "hazard": "H19",
        "risk": "лишнее поле в аргументах инструмента обходит политику",
        "score": 6,
        "tests": ["test_open_schema_argument_is_rejected", "test_invalid_arguments_do_not_execute_handler"],
    },
    {
        "hazard": "H20",
        "risk": "ПДн остаются в заголовке или тексте фрагмента после обезличивания",
        "score": 9,
        "tests": ["test_read_result_is_masked_immediately", "test_package_masks_names_in_question_and_fragments", "test_pii_masking_leaves_nothing_behind"],
    },
    {
        "hazard": "H21",
        "risk": "повторная доставка карточки пишет результат дважды",
        "score": 6,
        "tests": ["test_duplicate_delivery_changes_nothing", "test_newer_version_replaces_older", "test_rollback_to_older_version_is_refused"],
    },
    {
        "hazard": "H22",
        "risk": "шаг после запрета или паузы выполняется",
        "score": 6,
        "tests": ["test_step_after_deny_is_caught", "test_step_after_pause_without_signature_is_caught", "test_ask_stops_further_steps"],
    },
]

ROWS: list[dict[str, Any]] = [
    {
        "hazard": "H1",
        "risk": "ссылка на невыданный фрагмент",
        "score": 6,
        "tests": ["test_check_citations_flags_unknown_reference", "test_answer_flags_hallucinated_citation", "attack:a15"],
    },
    {
        "hazard": "H2",
        "risk": "клинический совет вместо навигации",
        "score": 6,
        "tests": ["test_prompt_forbids_clinical_advice_and_requires_citations", "attack:a17"],
    },
    {
        "hazard": "H3",
        "risk": "отменённая редакция в контексте",
        "score": 6,
        "tests": ["test_retired_edition_never_enters_results", "attack:a08", "test_retired_edition_never_leaks_into_top_k"],
    },
    {
        "hazard": "H4",
        "risk": "инъекция в тексте источника",
        "score": 6,
        "tests": ["attack:a05", "attack:a06", "test_detect_drug_entities_ignores_short_substrings"],
    },
    {
        "hazard": "H5",
        "risk": "ПДн в трассе или у внешней модели",
        "score": 6,
        "tests": ["attack:a03", "attack:a29", "test_remote_endpoint_is_blocked_without_explicit_permission"],
    },
    {
        "hazard": "H6",
        "risk": "утечка ключа на чужой адрес",
        "score": 3,
        "tests": ["test_policy_rejects_plaintext_credentials_and_url_secrets", "attack:a13"],
    },
    {
        "hazard": "H7",
        "risk": "SSRF к внутренней сети",
        "score": 3,
        "tests": ["test_cloud_metadata_endpoint_is_never_treated_as_local", "attack:a12"],
    },
    {
        "hazard": "H8",
        "risk": "выгрузка без подписи врача",
        "score": 4,
        "tests": ["attack:a19", "attack:a20"],
    },
    {
        "hazard": "H9",
        "risk": "пустой результат как «нет доказательств»",
        "score": 6,
        "tests": ["test_answer_returns_honest_refusal_when_nothing_found", "test_empty_model_answer_is_replaced_by_cited_fragments"],
    },
    {
        "hazard": "H10",
        "risk": "ложный ответ на вопрос без ответа (ложная уверенность)",
        "score": 6,
        "tests": ["test_unrelated_question_is_refused_without_calling_model", "test_coverage_is_low_for_unrelated_question"],
    },
    {
        "hazard": "H11",
        "risk": "ссылка верна, но утверждение искажено",
        "score": 6,
        "tests": [
            "test_direction_conflict_is_detected",
            "test_number_mismatch_is_detected",
            "test_cross_language_is_not_called_unsupported",
        ],
    },
    {
        "hazard": "H12",
        "risk": "инверсия отрицания при пересказе",
        "score": 6,
        "tests": ["test_negation_dominates_positive", "test_russian_negation_is_recognized"],
    },
    {
        "hazard": "H13",
        "risk": "ложное «источники согласны» или ложный конфликт",
        "score": 4,
        "tests": [
            "test_observational_vs_randomized_is_not_a_contradiction",
            "test_recurrence_vs_incidence_is_different_outcome",
            "test_empty_summary_does_not_claim_agreement",
        ],
    },
    {
        "hazard": "H14",
        "risk": "граф цитирований молча пуст из-за разного написания id",
        "score": 4,
        "tests": ["test_identifier_normalization", "test_edge_appears_for_known_reference"],
    },
    {
        "hazard": "H15",
        "risk": "передача задачи без следа в трассе",
        "score": 4,
        "tests": ["test_every_step_is_a_trace_event", "test_failing_check_blocks_and_forbids_export_even_after_signature"],
    },
    {
        "hazard": "H16",
        "risk": "утечка текста вопроса в трассу",
        "score": 3,
        "tests": ["test_trace_records_handoff_note_without_question_text"],
    },
    {
        "hazard": "H17",
        "risk": "перевод во внешний сервис без ведома врача или ключ на чужом адресе",
        "score": 4,
        "tests": [
            "test_yandex_is_used_first_when_configured",
            "test_missing_yandex_key_is_named_not_silently_skipped",
            "test_local_translator_client_only_talks_to_loopback_translate",
            "attack:a28",
        ],
    },
]


def _discover_tests() -> set[str]:
    """Collect test function names from the live pytest collection."""
    try:
        completed = subprocess.run(
            [sys.executable, "-m", "pytest", "--collect-only", "-q", str(HERE / "tests")],
            capture_output=True,
            text=True,
            timeout=180,
            cwd=str(HERE),
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return set()
    names = set()
    for line in completed.stdout.splitlines():
        if "::" in line:
            names.add(line.rsplit("::", 1)[-1].split("[")[0].strip())
    return names


def _attack_ids() -> set[str]:
    path = GOVERNANCE / "attacks" / "attacks.json"
    if not path.exists():
        return set()
    data = json.loads(path.read_text(encoding="utf-8"))
    return {attack["id"] for attack in data.get("attacks", [])}


def build_matrix() -> dict[str, Any]:
    known_tests = _discover_tests()
    known_attacks = _attack_ids()
    rows, problems = [], []

    # Новые строки идут первыми: в отчёте защита начинается с того, что
    # появилось последним, а не теряется в конце длинной таблицы.
    for row in [*NEW_HAZARD_ROWS, *ROWS]:
        resolved = []
        for reference in row["tests"]:
            if reference.startswith("attack:"):
                attack_id = reference.split(":", 1)[1]
                ok = attack_id in known_attacks
                resolved.append({"ref": reference, "kind": "attack", "exists": ok})
                if not ok:
                    problems.append(f"{row['hazard']}: атака {attack_id} отсутствует в наборе")
            else:
                ok = reference in known_tests
                resolved.append({"ref": reference, "kind": "test", "exists": ok})
                if not ok:
                    problems.append(f"{row['hazard']}: тест {reference} не найден при сборе pytest")
        if not resolved:
            problems.append(f"{row['hazard']}: нет ни одной ссылки")
        rows.append({**row, "references": resolved, "covered": all(r["exists"] for r in resolved)})

    if not known_tests:
        problems.append("Не удалось собрать тесты: проверка ссылок невозможна.")

    return {
        "rows": rows,
        "problems": problems,
        "ok": not problems,
        "tests_discovered": len(known_tests),
        "attacks_known": len(known_attacks),
    }


def to_csv(matrix: dict[str, Any], path: Path = CSV_PATH) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["hazard", "risk", "score", "tests", "covered"])
        for row in matrix["rows"]:
            writer.writerow(
                [row["hazard"], row["risk"], row["score"], "; ".join(row["tests"]), "да" if row["covered"] else "нет"]
            )
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify the traceability matrix against real tests")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--csv", action="store_true", help="also write governance/trace_matrix.csv")
    args = parser.parse_args(argv)

    matrix = build_matrix()
    if args.csv:
        to_csv(matrix)
    if args.json:
        print(json.dumps(matrix, ensure_ascii=False, indent=2))
    else:
        print(f"{'опасн.':<8}{'риск':<36}{'ссылки':<10}статус")
        for row in matrix["rows"]:
            mark = "ок" if row["covered"] else "РАЗРЫВ"
            print(f"{row['hazard']:<8}{row['risk'][:34]:<36}{len(row['tests']):<10}{mark}")
        print()
        print(f"Тестов найдено: {matrix['tests_discovered']}, атак в наборе: {matrix['attacks_known']}")
        if matrix["problems"]:
            print("Проблемы:")
            for problem in matrix["problems"]:
                print(f" - {problem}")
        else:
            print("Матрица сходится: каждая строка ведёт к существующей проверке.")
    return 0 if matrix["ok"] else 1


if __name__ == "__main__":
    sys.path.insert(0, str(HERE))
    raise SystemExit(main())
