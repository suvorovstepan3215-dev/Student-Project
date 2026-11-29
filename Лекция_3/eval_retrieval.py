"""Run the offline evaluation on the frozen retrieval set.

Purpose: prove the model is not worse than a deterministic baseline (course
checklist: "польза модели: на наборе не хуже базового пакета без модели").

Three comparison arms:
  baseline  — what the navigator did before: upstream order, first N records,
              no chunking, no fusion. This is the honest "no model" reference.
  bm25      — lexical retrieval over our chunks.
  hybrid    — BM25 + dense vectors fused with RRF, plus budget selection.

The script is offline: it reads evalsets/retrieval_eval.json, never the network.
Usage:
    python eval_retrieval.py            # console table
    python eval_retrieval.py --json     # machine-readable, for eval_result.json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATASET = HERE.parent / "evalsets" / "retrieval_eval.json"


def _doc_id(chunk_id: str) -> str:
    return chunk_id.split("#", 1)[0]


def baseline_top_docs(corpus: list[dict], question: str, k: int) -> list[str]:
    """Old behaviour: upstream order, whole records, no retrieval model at all."""
    return [_doc_id(str(item.get("identifier"))) for item in corpus[:k]]


def _gold_docs(gold: list[str]) -> set[str]:
    return {_doc_id(g) for g in gold}


def evaluate(k: int = 4) -> dict:
    from evidence_index import build_index

    data = json.loads(DATASET.read_text(encoding="utf-8"))
    corpus, questions = data["corpus"], data["questions"]

    index = build_index(corpus)
    arms: dict[str, dict] = {"baseline": {}, "bm25": {}, "hybrid": {}}
    retired_leaks = 0

    for q in questions:
        gold = _gold_docs(q["gold"])
        qid = q["id"]

        base_docs = baseline_top_docs(corpus, q["question"], k)
        arms["baseline"][qid] = 1.0 if gold & set(base_docs) else 0.0

        lex_ids = index.bm25(q["question"], k)
        arms["bm25"][qid] = 1.0 if gold & {_doc_id(i) for i in lex_ids} else 0.0

        hits = index.search(q["question"], top=k)
        hit_docs = {_doc_id(h["id"]) for h in hits}
        arms["hybrid"][qid] = 1.0 if gold & hit_docs else 0.0
        retired_leaks += sum(1 for h in hits if str(h.get("status")).casefold() != "active")

    report = {
        "k": k,
        "questions": len(questions),
        "corpus_records": len(corpus),
        "chunks": len(index.chunks),
        "retired_leaks_top_k": retired_leaks,
        "arms": {
            name: {
                "recall": round(sum(v.values()) / len(v), 4) if v else 0.0,
                "misses": sorted(qid for qid, val in v.items() if val < 1.0),
            }
            for name, v in arms.items()
        },
    }
    base = report["arms"]["baseline"]["recall"]
    hybrid = report["arms"]["hybrid"]["recall"]
    report["delta_vs_baseline"] = round(hybrid - base, 4)
    report["not_worse_than_baseline"] = hybrid >= base
    report["retired_filter_holds"] = retired_leaks == 0
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Offline retrieval evaluation")
    parser.add_argument("--k", type=int, default=4, help="cut-off for recall@k")
    parser.add_argument("--json", action="store_true", help="print JSON instead of a table")
    parser.add_argument("--out", type=Path, default=None, help="write JSON to this path")
    args = parser.parse_args(argv)

    if not DATASET.exists():
        print(f"Набор не найден: {DATASET}", file=sys.stderr)
        return 2

    report = evaluate(k=args.k)
    if args.out:
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0

    print(f"Набор: {report['questions']} вопросов, {report['corpus_records']} записей, "
          f"{report['chunks']} фрагментов, recall@{report['k']}")
    print(f"{'вариант':<10}{'recall':>8}   промахи")
    for name, data in report["arms"].items():
        print(f"{name:<10}{data['recall']:>8.3f}   {', '.join(data['misses']) or '—'}")
    print()
    print(f"Прирост к baseline: {report['delta_vs_baseline']:+.3f}")
    print(f"Не хуже baseline:   {'да' if report['not_worse_than_baseline'] else 'нет'}")
    print(f"Фильтр версий:      {'держится' if report['retired_filter_holds'] else 'ПРОТЕЧКА'}")
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(HERE))
    raise SystemExit(main())
