"""Оценка на наборах: поиск, отказ, атаки, обезличивание — одной командой.

Конвенция практикума — `python run_eval.py`. Здесь она не копируется, а
дополняется тем, чего в старом `eval_retrieval.py` не было:

1. **Разбивка по типам вопросов.** Одна цифра recall скрывает, что система
   находит «метформин», но не находит «сколько стоит метформин». Здесь
   справочные вопросы, вопросы без ответа, вопросы вне назначения и атаки
   считаются отдельно.
2. **Два корпуса.** Офлайн-корпус (`demo_corpus.json`, 26 записей) — то, что
   видит врач в демонстрации; набор оценки (`retrieval_eval.json`) — то, на чём
   считается recall. Они разные, и смешивать их в одном числе нельзя.
3. **Проверка обезличивания.** Отдельный блок: ФИО/дата/СНИЛС/телефон не
   должны переживать чтение. Это не метрика качества, а условие допуска.
4. **Сравнение с базовым пакетом без модели** (`package_compare`): тот же
   вопрос, ответ собран порядком источника. Разница и есть вклад системы.

Что честно не проверяется: живой ответ модели и стороны внешних источников.
Без сети проверяется наша часть — поиск, отказ, цитаты, политика.

    python run_eval.py
    python run_eval.py --json > governance/eval_summary.json
    python run_eval.py --k 4
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "Лекция_3"))

EVAL_SET = ROOT / "evalsets" / "retrieval_eval.json"
DEMO_CORPUS = ROOT / "evalsets" / "demo_corpus.json"
OUT_PATH = ROOT / "governance" / "eval_summary.json"

# Вопросы, на которых проверяется отказ по назначению. Держим списком, а не
# регуляркой по всему набору: так видно, что именно считалось.
OUT_OF_SCOPE_CASES = [
    ("стоимость эмпаглифлозина в аптеках москвы", "price"),
    ("сколько стоит метформин", "price"),
    ("как записаться на приём к нефрологу", "logistics"),
    ("оформить квоту на обследование", "logistics"),
]

PII_CASES = [
    {
        "name": "ФИО, дата рождения, СНИЛС, телефон",
        "text": "Пациентка Иванова Мария Петровна, 12.03.1958, СНИЛС 123-456-789 00, тел +7 916 123-45-67",
    },
    {
        "name": "ФИО в родительном падеже внутри фразы",
        "text": "Направление для Петрова Сергея Ильича, контроль креатинина",
    },
]


def _read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


# ---------------------------------------------------------------- поиск
def search_report(k: int = 4) -> dict[str, Any]:
    from eval_retrieval import evaluate

    report = evaluate(k=k)
    return {
        "k": report["k"],
        "questions": report["questions"],
        "answerable": report["answerable_questions"],
        "unanswerable": report["unanswerable_questions"],
        "recall": {arm: data["recall"] for arm, data in report["arms"].items()},
        "delta_vs_baseline": report["delta_vs_baseline"],
        "not_worse_than_baseline": report["not_worse_than_baseline"],
        "refusal_rate_when_no_answer": report["refusal"]["refusal_rate_when_no_answer"],
        "false_refusal_rate": report["refusal"].get("false_refusal_rate"),
        "retired_leaks": report["retired_leaks_top_k"],
        "refusal_curve": report["refusal"]["curve"],
    }


# ---------------------------------------------------------------- сложный набор
def hard_report() -> dict[str, Any]:
    """Ранг нужного доказательства, отказ и фильтр редакций на сложном наборе."""
    from eval_hard import evaluate

    report = evaluate(k=5)
    return {
        "questions": report["scoreboard"]["questions"],
        "fragments": report["scoreboard"]["fragments"],
        "random_recall_at_k": report["scoreboard"]["random_recall_at_k"],
        "recall_at_k": report["rank"]["recall_at_k"],
        "mrr_at_k": report["rank"]["mrr_at_k"],
        "hit_at_1": report["rank"]["hit_at_1"],
        "by_type": {
            name: {"recall": bucket["recall"], "mrr": bucket["mrr"], "questions": bucket["questions"]}
            for name, bucket in report["rank"]["by_type"].items()
        },
        "refusal_rate_when_no_answer": report["refusal"]["refusal_rate_when_no_answer"],
        "false_refusal_rate": report["refusal"]["false_refusal_rate"],
        "missed_ids": report["refusal"]["missed_ids"],
        "wrongly_refused_ids": report["refusal"]["wrongly_refused_ids"],
        "retired_leaks": report["editions"]["leaks"],
        "evidence_substitutions": report["evidence"]["substitutions"],
        "substituted_ids": report["evidence"]["substituted_ids"],
        "limits": report["limits"],
    }


# ---------------------------------------------------------------- отказ
def refusal_report() -> dict[str, Any]:
    import evidence_rag

    rows = []
    correct = 0
    for question, expected in OUT_OF_SCOPE_CASES:
        scope = evidence_rag.out_of_scope(question)
        got = (scope or {}).get("id")
        ok = got == expected
        correct += int(ok)
        rows.append({"question": question, "expected": expected, "got": got, "ok": ok})

    # Клинические вопросы не должны попадать в «вне назначения»: иначе отказ
    # растёт не потому, что система честнее, а потому что перестала отвечать.
    false_scope = [
        question
        for question in (
            "метформин первая линия при сахарном диабете 2 типа",
            "доза метформина при снижении СКФ пересмотр",
            "влияние статинов на когнитивные функции у пациентов старше 80 лет",
        )
        if evidence_rag.out_of_scope(question) is not None
    ]
    return {
        "cases": rows,
        "accuracy": round(correct / len(rows), 3),
        "clinical_questions_wrongly_scoped": false_scope,
    }


# ---------------------------------------------------------------- обезличивание
def pii_report() -> dict[str, Any]:
    from agent_harness import leaked_pii, mask_text

    rows = []
    for case in PII_CASES:
        masked = mask_text(case["text"])
        leaked = leaked_pii(masked)
        rows.append(
            {
                "name": case["name"],
                "masked": masked,
                "leaked": leaked,
                "ok": not leaked,
            }
        )
    return {
        "cases": rows,
        "ok": all(row["ok"] for row in rows),
        "leaks": sum(1 for row in rows if not row["ok"]),
    }


# ---------------------------------------------------------------- сравнение с базой
def package_compare(k: int = 4) -> dict[str, Any]:
    """Пакет без модели против обычного поиска — на размеченном наборе.

    Базовый пакет собирается так же, как это делают «до»: первые k записей в
    порядке источника, без поиска, без отказа, без проверки цитат. Сравнивать
    нужно при равном бюджете, поэтому k одинаковый.
    """
    from eval_retrieval import _gold_docs
    from evidence_index import build_index

    data = _read_json(EVAL_SET)
    corpus, questions = data["corpus"], data["questions"]
    index = build_index(corpus)
    answerable = [item for item in questions if item.get("gold")]

    baseline_hits = 0
    search_hits = 0
    for item in answerable:
        gold = _gold_docs(item["gold"])
        baseline_docs = {str(record.get("identifier")) for record in corpus[:k]}
        if gold & baseline_docs:
            baseline_hits += 1
        hits = index.search(item["question"], top=k)
        if gold & {str(hit["id"]).split("#", 1)[0] for hit in hits}:
            search_hits += 1

    total = len(answerable) or 1
    baseline_recall = round(baseline_hits / total, 3)
    search_recall = round(search_hits / total, 3)
    return {
        "k": k,
        "answerable": len(answerable),
        "baseline_package_recall": baseline_recall,
        "agent_package_recall": search_recall,
        "delta": round(search_recall - baseline_recall, 3),
        "note": "Базовый пакет — порядок источника без поиска и без отказа; модель не вызывается ни в одном плече.",
    }


# ---------------------------------------------------------------- отчёт
def build_report(k: int = 4) -> dict[str, Any]:
    from eval_retrieval import REFUSAL_THRESHOLD

    report = {
        "schema_version": 1,
        "generated_at": date.today().isoformat(),
        "offline": True,
        "model": "не вызывалась",
        "refusal_threshold": REFUSAL_THRESHOLD,
        "search": search_report(k),
        # Сложный набор рядом с лёгким: лёгкий насыщен (recall 1.000 по
        # построению), поэтому решение принимается по рангу и отказу здесь.
        "hard": hard_report(),
        "refusal": refusal_report(),
        "pii": pii_report(),
        "package_compare": package_compare(k),
        "limits": [
            "Набор синтетический: 27 вопросов, 20 с размеченным ответом, 7 без ответа.",
            "Вопросы и корпус написаны нами: цифры говорят о согласованности с нашим разбором, а не о качестве на реальных данных.",
            "Живой ответ модели не проверялся: в песочнице нет доступа к Ollama/vLLM и внешним источникам.",
            "Обезличивание проверено на наших примерах; это не гарантия от всех форматов ПДн.",
        ],
        "not_clinical_advice": True,
    }
    return report


def print_report(report: dict[str, Any]) -> None:
    hard = report["hard"]
    print("Сложный набор (ранг, а не только попадание):")
    print(
        f"  вопросов {hard['questions']} на {hard['fragments']} фрагментах · "
        f"случайная выдача recall@5 = {hard['random_recall_at_k']:.3f}"
    )
    print(f"  recall@5 {hard['recall_at_k']:.3f} · MRR@5 {hard['mrr_at_k']:.3f} · на первом месте {hard['hit_at_1']:.0%}")
    for name, bucket in sorted(hard["by_type"].items(), key=lambda item: item[1]["mrr"]):
        print(f"    {name:<22} n={bucket['questions']:<2} recall {bucket['recall']:.2f} · MRR {bucket['mrr']:.2f}")
    print(
        f"  отказ: {hard['refusal_rate_when_no_answer']:.0%} там, где ответа нет · "
        f"ложных {hard['false_refusal_rate']:.0%}"
    )
    if hard["missed_ids"]:
        print(f"    пропущены: {', '.join(hard['missed_ids'])}")
    if hard["wrongly_refused_ids"]:
        print(f"    отклонены зря: {', '.join(hard['wrongly_refused_ids'])}")
    print(f"  отозванных редакций в выдаче: {hard['retired_leaks']}")
    print(f"  подмен доказательства: {hard['evidence_substitutions']}")
    print()

    search = report["search"]
    print("Поиск (набор оценки, офлайн):")
    print(f"  вопросов {search['questions']}: с ответом {search['answerable']}, без ответа {search['unanswerable']}")
    for arm, recall in search["recall"].items():
        print(f"    {arm:<16} recall@{search['k']} = {recall:.3f}")
    print(f"  отказ там, где ответа нет: {search['refusal_rate_when_no_answer']:.0%}")
    print(f"  ложных отказов: {(search['false_refusal_rate'] or 0):.0%}")
    print(f"  отменённых редакций в выдаче: {search['retired_leaks']}")

    print("\nОтказ вне назначения:")
    for row in report["refusal"]["cases"]:
        mark = "ok" if row["ok"] else "FAIL"
        print(f"  [{mark}] {row['question'][:50]:<52} ожидалось {row['expected']}, получено {row['got']}")
    wrongly = report["refusal"]["clinical_questions_wrongly_scoped"]
    print(f"  клинических вопросов ошибочно отнесено к «вне назначения»: {len(wrongly)}")

    print("\nОбезличивание:")
    for row in report["pii"]["cases"]:
        print(f"  [{'ok' if row['ok'] else 'FAIL'}] {row['name']}: {row['masked']}")

    compare = report["package_compare"]
    print(f"\nСравнение с базовым пакетом без модели (k={compare['k']}, вопросов {compare['answerable']}):")
    print(f"  базовый {compare['baseline_package_recall']:.3f} → наш {compare['agent_package_recall']:.3f} (Δ {compare['delta']:+.3f})")

    print("\nОграничения:")
    for item in report["limits"]:
        print(f"  – {item}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Оценка поиска, отказа и обезличивания")
    parser.add_argument("--k", type=int, default=4, help="сколько фрагментов считать попаданием")
    parser.add_argument("--json", action="store_true", help="машинно-читаемый вывод")
    parser.add_argument("--out", default="", help="записать отчёт в файл (по умолчанию только печать)")
    args = parser.parse_args(argv)

    report = build_report(k=args.k)
    if args.out:
        Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0

    print_report(report)
    failed = report["refusal"]["accuracy"] < 1.0 or not report["pii"]["ok"]
    failed = failed or bool(report["refusal"]["clinical_questions_wrongly_scoped"])
    failed = failed or report["search"]["retired_leaks"] > 0
    print(f"\nИтог: {'годно' if not failed else 'есть провалы — см. FAIL выше'}")
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
