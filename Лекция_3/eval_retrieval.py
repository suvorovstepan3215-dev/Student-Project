"""Оценка поиска и честного отказа на размеченном наборе.

Два вопроса, на которые отвечает этот прогон, и они не равны по важности:

1. **Находит ли поиск нужный фрагмент** — recall@k. Это привычная метрика, но
   на малом корпусе она обманчива: 20 вопросов и 9 фрагментов дают шаг в 5
   процентных пунктов, поэтому промахи печатаются поимённо.

2. **Отказывается ли система, когда ответа нет** — отказ. Это важнее. Поиск
   всегда возвращает top-k: если в корпусе нет ответа, он вернёт «лучшее из
   плохого», и врач получит уверенную выдачу по вопросу, которого источник не
   касается. Ложная уверенность в медицине дороже пустого экрана.

Отказ реализован прозрачным правилом (`refusal_threshold`), а не моделью.
Правило выбрано по данным, а не подогнано: см. блок `refusal_curve` в отчёте —
на нём видно, какие пороги дают ложный отказ и какие пропускают неотвечаемый
вопрос. Числа в отчёте, а не в тексте README, потому что они меняются.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATASET = HERE.parent / "evalsets" / "retrieval_eval.json"

# Порог лексической опоры. Значение зафиксировано в release.yaml как часть
# релиза; менять его «под результат» нельзя — только новым релизом.
REFUSAL_THRESHOLD = 0.35


def _doc_id(chunk_id: str) -> str:
    return chunk_id.split("#", 1)[0]


def _gold_docs(gold: list[str]) -> set[str]:
    return {_doc_id(item) for item in gold}


def _expand(question: str) -> str:
    """Расширить вопрос так же, как это делает боевой поиск.

    Два расширения, и они про разное: названия классов (``expand_class_terms``)
    и клинические понятия (``expand_clinical_concepts``). Второе появилось
    потому, что на английском корпусе русский вопрос находил только русские
    клинические рекомендации — совпадали ровно те слова, которые в корпусе
    написаны по-русски.
    """
    from drug_entity import expand_class_terms, expand_clinical_concepts

    extra = [*expand_class_terms(question), *expand_clinical_concepts(question)]
    return f"{question} {' '.join(extra)}".strip() if extra else question


def baseline_top_docs(corpus: list[dict], question: str, k: int) -> list[str]:
    """Старое поведение: порядок источника, целые записи, без модели поиска."""
    return [_doc_id(str(item.get("identifier"))) for item in corpus[:k]]


def _query_terms_of(question: str) -> list[str]:
    """Термины запроса ровно так, как их строит боевой поиск."""
    from evidence_rag import build_query_terms, detect_drug_entities

    return build_query_terms(question, detect_drug_entities(question))


def support_scores(index, question: str, *, k: int = 4, lexical_threshold: float | None = None) -> dict:
    """Оба сигнала опоры для одного вопроса — из боевого правила отказа.

    Раньше здесь была своя копия метрики, и она мерила не то правило, которое
    видит врач: оценка считала по расширенному запросу и своему порогу, а
    `retrieve_fragments` — по своим терминам. Отчёт и поведение расходились.
    Теперь считается `evidence_rag.refusal_decision` — та же функция.
    """
    from evidence_rag import CONCEPT_THRESHOLD, REFUSAL_THRESHOLD, refusal_decision

    hits = index.search(_expand(question), top=max(k, 4))
    decision = refusal_decision(
        hits,
        question,
        query_terms=_query_terms_of(question),
        lexical_threshold=REFUSAL_THRESHOLD if lexical_threshold is None else lexical_threshold,
        concept_threshold=CONCEPT_THRESHOLD,
    )
    return decision


def refusal_curve(rows: list[dict], thresholds: list[float] | None = None) -> list[dict]:
    """Что происходит с отказом при разных порогах. Выбор правила должен быть виден."""
    values = thresholds or [0.2, 0.25, 0.3, 0.35, 0.4, 0.5, 0.6]
    curve = []
    for threshold in values:
        answered_ok = sum(1 for row in rows if row["answerable"] and row["support"] >= threshold)
        answerable = sum(1 for row in rows if row["answerable"])
        refused_bad = sum(1 for row in rows if not row["answerable"] and row["support"] < threshold)
        unanswerable = len(rows) - answerable
        curve.append(
            {
                "threshold": threshold,
                "answered_answerable": answered_ok,
                "answerable": answerable,
                "false_refusal_rate": round(1 - answered_ok / answerable, 3) if answerable else 0.0,
                "refused_unanswerable": refused_bad,
                "unanswerable": unanswerable,
                "refusal_rate_when_no_answer": round(refused_bad / unanswerable, 3) if unanswerable else 0.0,
            }
        )
    return curve


def evaluate(k: int = 4, *, threshold: float = REFUSAL_THRESHOLD) -> dict:
    from evidence_index import build_index

    data = json.loads(DATASET.read_text(encoding="utf-8"))
    corpus, questions = data["corpus"], data["questions"]

    index = build_index(corpus)
    arms: dict[str, dict[str, float]] = {"baseline": {}, "bm25": {}, "hybrid": {}, "hybrid_expanded": {}}
    retired_leaks = 0
    rows: list[dict] = []

    for question in questions:
        gold = _gold_docs(question.get("gold") or [])
        query = question["question"]
        qid = question["id"]
        answerable = bool(gold)
        expanded = _expand(query)

        base_docs = baseline_top_docs(corpus, query, k)
        arms["baseline"][qid] = 1.0 if gold & set(base_docs) else 0.0

        lex_ids = index.bm25(query, k)
        arms["bm25"][qid] = 1.0 if gold & {_doc_id(i) for i in lex_ids} else 0.0

        hits = index.search(query, top=k)
        arms["hybrid"][qid] = 1.0 if gold & {_doc_id(h["id"]) for h in hits} else 0.0
        retired_leaks += sum(1 for hit in hits if str(hit.get("status")).casefold() != "active")

        expanded_hits = index.search(expanded, top=k)
        arms["hybrid_expanded"][qid] = 1.0 if gold & {_doc_id(h["id"]) for h in expanded_hits} else 0.0

        decision = support_scores(index, query, k=k, lexical_threshold=threshold)
        rows.append(
            {
                "id": qid,
                "question": query,
                "answerable": answerable,
                "support": decision["lexical"],
                "concept_support": decision["concepts"],
                "gold": sorted(gold),
                "top_ids": [_doc_id(h["id"]) for h in expanded_hits],
                # Отказ — из того же правила, что в боевом пути.
                "refused": decision["refused"],
            }
        )

    answerable_rows = [row for row in rows if row["answerable"]]
    unanswerable_rows = [row for row in rows if not row["answerable"]]

    report: dict = {
        "k": k,
        "questions": len(questions),
        "answerable_questions": len(answerable_rows),
        "unanswerable_questions": len(unanswerable_rows),
        "corpus_records": len(corpus),
        "chunks": len(index.chunks),
        "retired_leaks_top_k": retired_leaks,
        "arms": {
            name: {
                # Отказ — не промах поиска: неотвечаемый вопрос не должен портить recall.
                "recall": round(
                    sum(value for qid, value in values.items() if qid in {row["id"] for row in answerable_rows})
                    / max(1, len(answerable_rows)),
                    4,
                ),
                "questions": len(answerable_rows),
                "misses": sorted(qid for qid, value in values.items() if value < 1.0 and qid in {r["id"] for r in answerable_rows}),
            }
            for name, values in arms.items()
        },
    }

    baseline_recall = report["arms"]["baseline"]["recall"]
    hybrid_recall = report["arms"]["hybrid_expanded"]["recall"]
    report["delta_vs_baseline"] = round(hybrid_recall - baseline_recall, 4)
    report["not_worse_than_baseline"] = hybrid_recall >= baseline_recall
    report["retired_filter_holds"] = retired_leaks == 0

    # ---------- отказ ----------
    refused_when_no_answer = sum(1 for row in unanswerable_rows if row["refused"])
    wrongly_refused = sum(1 for row in answerable_rows if row["refused"])
    report["refusal"] = {
        "threshold": threshold,
        "rule": "отказ, если максимальная доля терминов запроса в одном найденном фрагменте ниже порога",
        "refused_when_no_answer": refused_when_no_answer,
        "unanswerable": len(unanswerable_rows),
        "refusal_rate_when_no_answer": round(refused_when_no_answer / len(unanswerable_rows), 3)
        if unanswerable_rows
        else 0.0,
        "wrongly_refused": wrongly_refused,
        "answerable": len(answerable_rows),
        "false_refusal_rate": round(wrongly_refused / len(answerable_rows), 3) if answerable_rows else 0.0,
        "missed_ids": sorted(row["id"] for row in unanswerable_rows if not row["refused"]),
        "wrongly_refused_ids": sorted(row["id"] for row in answerable_rows if row["refused"]),
        "curve": refusal_curve(rows),
        "limits": [
            "Лексический сигнал слабее смыслового: вопрос на русском по английским источникам "
            "может быть отклонён или принят неверно.",
            "Набор синтетический и малый (27 вопросов); это проверка правила, а не измерение качества.",
            "Порог фиксирован в release.yaml и не подбирается под результат.",
        ],
    }
    report["rows"] = sorted(rows, key=lambda row: (row["answerable"], row["support"]))
    report["not_clinical_advice"] = True
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Offline retrieval and refusal evaluation")
    parser.add_argument("--k", type=int, default=4, help="cut-off for recall@k")
    parser.add_argument("--threshold", type=float, default=REFUSAL_THRESHOLD, help="refusal threshold")
    parser.add_argument("--json", action="store_true", help="print JSON instead of a table")
    parser.add_argument("--out", type=Path, default=None, help="write JSON to this path")
    args = parser.parse_args(argv)

    if not DATASET.exists():
        print(f"Набор не найден: {DATASET}", file=sys.stderr)
        return 2

    report = evaluate(k=args.k, threshold=args.threshold)
    if args.out:
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0

    print(
        f"Набор: {report['questions']} вопросов "
        f"({report['answerable_questions']} с ответом, {report['unanswerable_questions']} без ответа), "
        f"{report['corpus_records']} записей, {report['chunks']} фрагментов, recall@{report['k']}"
    )
    print(f"{'вариант':<18}{'recall':>8}   промахи")
    for name, data in report["arms"].items():
        print(f"{name:<18}{data['recall']:>8.3f}   {', '.join(data['misses']) or '—'}")
    print()
    print(f"Прирост к baseline: {report['delta_vs_baseline']:+.3f}")
    print(f"Не хуже baseline:   {'да' if report['not_worse_than_baseline'] else 'нет'}")
    print(f"Фильтр версий:      {'держится' if report['retired_filter_holds'] else 'ПРОТЕЧКА'}")
    print()
    refusal = report["refusal"]
    print(f"Отказ при пороге {refusal['threshold']}:")
    print(
        f"  неотвечаемых отклонено: {refusal['refused_when_no_answer']}/{refusal['unanswerable']} "
        f"({refusal['refusal_rate_when_no_answer']:.0%})"
    )
    print(
        f"  отвечаемых отклонено ошибочно: {refusal['wrongly_refused']}/{refusal['answerable']} "
        f"({refusal['false_refusal_rate']:.0%})"
    )
    if refusal["missed_ids"]:
        print(f"  пропущены (ответа нет, но не отклонены): {', '.join(refusal['missed_ids'])}")
    if refusal["wrongly_refused_ids"]:
        print(f"  отклонены зря: {', '.join(refusal['wrongly_refused_ids'])}")
    print()
    print(f"{'порог':>7}{'ложный отказ':>15}{'отказ без ответа':>19}")
    for point in refusal["curve"]:
        print(
            f"{point['threshold']:>7.2f}{point['false_refusal_rate']:>14.0%}"
            f"{point['refusal_rate_when_no_answer']:>19.0%}"
        )
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(HERE))
    raise SystemExit(main())
