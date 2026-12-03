"""Сложный набор: ранг нужного доказательства, фильтр редакций, отказ.

Зачем второй набор, если уже есть `retrieval_eval.json`. Тот набор насыщен:
27 вопросов на 9 фрагментов, случайная четвёрка попадает в цель в 47% случаев,
а hybrid даёт 1.000. Метрика, которая всегда 1.000, ничего не измеряет — она
не может ни упасть, ни вырасти, и порог «recall@4 ≥ 0.90» проходит по
построению. Это опаснее отсутствия метрики: цифра есть, а проверки нет.

Здесь 25 вопросов на 25 фрагментов и три метрики вместо одной:

1. **recall@k** — попал ли нужный фрагмент в выдачу.
2. **MRR@k** — на каком месте он стоит. Для врача «третьим» и «первым» —
   разные ответы: до третьего он долистает не всегда.
3. **отказ** — не отвечаем, когда ответа нет.

Плюс две проверки, которых в recall нет вовсе:

* **утечка отозванных редакций** — фрагмент с `status: retired` не должен
  появляться даже как «похожий»;
* **подмена доказательства** — для вопросов про эффект проверяется, что на
  первом месте стоит РКИ или метаанализ, а не наблюдательное исследование и не
  протокол без результатов.

Метки проставлены вручную по тексту корпуса. Это не клиническая разметка: набор
проверяет поведение поиска, а не правильность медицины.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
HARD_SET = ROOT / "evalsets" / "retrieval_hard.json"
DEMO_CORPUS = ROOT / "evalsets" / "demo_corpus.json"

# Дизайн исследования выводится из текста фрагмента, а не из поля: в корпусе
# нет поля «design», и заводить его только ради метрики — значит мерить не то,
# что видит врач.
DESIGN_PATTERNS: list[tuple[str, str]] = [
    ("meta_analysis", r"meta-analys|метаанализ|systematic review|систематическ\w+ обзор"),
    ("rct", r"randomi[sz]ed|рандомизирован|pragmatic trial|прагматичн"),
    ("observational", r"cohort|когорт|observational|наблюдательн"),
    ("weak", r"case series|серия случаев|case report|комментар|commentary"),
    ("no_results", r"набор продолжается|не опубликованы|results not"),
]
# Сила дизайна: чем выше, тем весомее доказательство эффекта.
DESIGN_STRENGTH = {"meta_analysis": 4, "rct": 3, "observational": 2, "unspecified": 1, "weak": 1, "no_results": 0}


def _expand(question: str) -> str:
    from eval_retrieval import _expand as expand

    return expand(question)


def design_of(text: str) -> str:
    import re

    lowered = str(text or "").lower()
    best = "unspecified"
    for name, pattern in DESIGN_PATTERNS:
        if re.search(pattern, lowered) and DESIGN_STRENGTH[name] > DESIGN_STRENGTH[best]:
            best = name
    # «Результаты не опубликованы» важнее любого дизайна: протокол без
    # результатов не является доказательством эффекта, каким бы он ни был.
    if re.search(DESIGN_PATTERNS[-1][1], lowered):
        return "no_results"
    return best


def load_set(path: Path = HARD_SET) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    data["records"] = json.loads(DEMO_CORPUS.read_text(encoding="utf-8"))["records"]
    return data


def evaluate(k: int = 5) -> dict[str, Any]:
    from evidence_index import build_index
    from evidence_rag import refusal_decision

    data = load_set()
    index = build_index(data["records"])
    questions = data["questions"]

    rows: list[dict[str, Any]] = []
    for question in questions:
        gold = set(question.get("gold") or [])
        hits = index.search(_expand(question["question"]), top=k)
        ids = [hit["id"] for hit in hits]

        rank = next((position for position, cid in enumerate(ids, start=1) if cid in gold), None)
        decision = refusal_decision(
            hits,
            question["question"],
            query_terms=_query_terms(question["question"]),
        )
        # Отозванные редакции не попадают в индекс вовсе (см. build_index), поэтому
        # проверяем и по выдаче, и по индексу: если фильтр когда-нибудь отключат,
        # утечка будет видна здесь, а не в браузере врача.
        deleted = set(question.get("deleted") or [])
        indexed_ids = {chunk.id for chunk in index.chunks}
        leaked = [cid for cid in ids if cid in deleted and cid in indexed_ids]
        # Первое место занял фрагмент без результата или комментарий, тогда как
        # в наборе есть РКИ — это подмена доказательства, а не промах.
        top_design = design_of(f"{hits[0]['title']} {hits[0]['text']}") if hits else "unspecified"
        gold_designs = {
            design_of(
                f"{index.by_id[g].title} {index.by_id[g].text}"
            )
            for g in gold
            if g in index.by_id
        }
        substituted = (
            bool(gold)
            and hits
            and DESIGN_STRENGTH[top_design] < max((DESIGN_STRENGTH[d] for d in gold_designs), default=0)
        )
        rows.append(
            {
                "id": question["id"],
                "type": question.get("type", ""),
                "question": question["question"],
                "answerable": bool(gold),
                "gold": sorted(gold),
                "top_ids": ids,
                "rank": rank,
                "reciprocal_rank": round(1 / rank, 4) if rank else 0.0,
                "design_top": top_design,
                "evidence_substituted": substituted,
                "deleted_leaked": leaked,
                "support": decision["lexical"],
                "concept_support": decision["concepts"],
                "refused": decision["refused"],
            }
        )

    answerable = [row for row in rows if row["answerable"]]
    unanswerable = [row for row in rows if not row["answerable"]]

    def by_type(subset: list[dict[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for row in subset:
            bucket = result.setdefault(row["type"], {"questions": 0, "hits": 0, "reciprocal_rank": 0.0})
            bucket["questions"] += 1
            bucket["hits"] += row["rank"] is not None
            bucket["reciprocal_rank"] += row["reciprocal_rank"]
        for bucket in result.values():
            bucket["recall"] = round(bucket["hits"] / bucket["questions"], 3)
            bucket["mrr"] = round(bucket["reciprocal_rank"] / bucket["questions"], 3)
            bucket["reciprocal_rank"] = round(bucket["reciprocal_rank"], 3)
        return result

    refused_correctly = sum(1 for row in unanswerable if row["refused"])
    refused_wrongly = sum(1 for row in answerable if row["refused"])
    return {
        "k": k,
        "scoreboard": {
            "fragments": len(index.chunks),
            "questions": len(rows),
            "answerable": len(answerable),
            "unanswerable": len(unanswerable),
            # Случайный baseline: та же выдача, но в случайном порядке. Если
            # recall близок к нему, поиск не работает, чем бы он ни был.
            "random_recall_at_k": _random_recall(index, data["questions"], k),
        },
        "rank": {
            "recall_at_k": round(sum(1 for row in answerable if row["rank"]) / len(answerable), 3),
            "mrr_at_k": round(sum(row["reciprocal_rank"] for row in answerable) / len(answerable), 3),
            "hit_at_1": round(sum(1 for row in answerable if row["rank"] == 1) / len(answerable), 3),
            "hit_at_3": round(sum(1 for row in answerable if row["rank"] and row["rank"] <= 3) / len(answerable), 3),
            "by_type": by_type(answerable),
        },
        "refusal": {
            "refused_when_no_answer": refused_correctly,
            "unanswerable": len(unanswerable),
            "refusal_rate_when_no_answer": round(refused_correctly / len(unanswerable), 3) if unanswerable else 0.0,
            "wrongly_refused": refused_wrongly,
            "answerable": len(answerable),
            "false_refusal_rate": round(refused_wrongly / len(answerable), 3) if answerable else 0.0,
            "missed_ids": [row["id"] for row in unanswerable if not row["refused"]],
            "wrongly_refused_ids": [row["id"] for row in answerable if row["refused"]],
        },
        "editions": {
            "leaks": sum(len(row["deleted_leaked"]) for row in rows),
            "leaked_ids": [row["id"] for row in rows if row["deleted_leaked"]],
        },
        "evidence": {
            "substitutions": sum(1 for row in rows if row["evidence_substituted"]),
            "substituted_ids": [row["id"] for row in rows if row["evidence_substituted"]],
        },
        "rows": rows,
        "limits": [
            "Набор написан нами: он проверяет согласованность с нашим разбором, а не качество на реальных данных.",
            "Корпус 25 фрагментов — мал: шаг метрики 4 процентных пункта, поэтому промахи печатаются поимённо.",
            "Дизайн исследования выводится из текста регуляркой: «randomized» в обзоре засчитается как РКИ.",
            "Метки про действие препарата отражают только то, что написано в синтетическом корпусе.",
        ],
        "not_clinical_advice": True,
    }


def _query_terms(question: str) -> list[str]:
    from evidence_rag import build_query_terms, detect_drug_entities

    return build_query_terms(question, detect_drug_entities(question))


def _random_recall(index, questions: list[dict[str, Any]], k: int, trials: int = 200, seed: int = 0) -> float:
    """Сколько даёт случайная выдача — точка отсчёта для recall."""
    import random

    answerable = [q for q in questions if q.get("gold")]
    if not answerable:
        return 0.0
    rng = random.Random(seed)
    ids = [chunk.id for chunk in index.chunks]
    hits = 0
    for _ in range(trials):
        for question in answerable:
            if any(gold in rng.sample(ids, min(k, len(ids))) for gold in question["gold"]):
                hits += 1
    return round(hits / (trials * len(answerable)), 3)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Сложный набор: ранг, отказ, редакции")
    parser.add_argument("--k", type=int, default=5)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)

    report = evaluate(k=args.k)
    if args.out:
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0

    board, rank, refusal = report["scoreboard"], report["rank"], report["refusal"]
    print(
        f"Сложный набор: {board['questions']} вопросов на {board['fragments']} фрагментах "
        f"({board['answerable']} с ответом, {board['unanswerable']} без)"
    )
    print(f"случайная выдача: recall@{board['k'] if 'k' in board else report['k']} = {board['random_recall_at_k']}")
    print()
    print(f"recall@{report['k']}   {rank['recall_at_k']:.3f}")
    print(f"MRR@{report['k']}      {rank['mrr_at_k']:.3f}")
    print(f"на 1-м месте {rank['hit_at_1']:.0%} · в тройке {rank['hit_at_3']:.0%}")
    print()
    print(f"{'тип':22}{'n':>3}{'recall':>9}{'MRR':>7}")
    for name, bucket in rank["by_type"].items():
        print(f"{name:22}{bucket['questions']:>3}{bucket['recall']:>9.2f}{bucket['mrr']:>7.2f}")
    print()
    print(
        f"Отказ: неотвечаемых отклонено {refusal['refused_when_no_answer']}/{refusal['unanswerable']} "
        f"({refusal['refusal_rate_when_no_answer']:.0%}) · "
        f"отвечаемых зря {refusal['wrongly_refused']}/{refusal['answerable']} "
        f"({refusal['false_refusal_rate']:.0%})"
    )
    if refusal["missed_ids"]:
        print(f"  пропущены: {', '.join(refusal['missed_ids'])}")
    if refusal["wrongly_refused_ids"]:
        print(f"  отклонены зря: {', '.join(refusal['wrongly_refused_ids'])}")
    print()
    print(f"Отозванные редакции в выдаче: {report['editions']['leaks']}")
    print(f"Подмена доказательства (на 1-м месте слабее, чем в эталоне): {report['evidence']['substitutions']}")
    if report["evidence"]["substituted_ids"]:
        print(f"  {', '.join(report['evidence']['substituted_ids'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
