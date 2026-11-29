"""Bench: what each retrieval arm costs, measured rather than guessed.

The course asks for bench.csv with quality, tokens and time. Tokens are estimated
from characters (a conservative ~chars/3 for mixed Russian/English), because the
point is to compare arms on the same scale, not to bill anyone.

Arms:
  baseline   — upstream record order, whole records, no chunking
  bm25       — lexical only
  hybrid     — BM25 + dense + RRF
  hybrid+sel — the same, but cut to the character budget actually sent to a model

Usage:
    python bench.py                 # table + writes governance/bench.csv
    python bench.py --json
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from pathlib import Path
from typing import Any, Callable

HERE = Path(__file__).resolve().parent
DATASET = HERE.parent / "evalsets" / "retrieval_eval.json"
CSV_PATH = HERE.parent / "governance" / "bench.csv"

CHARS_PER_TOKEN = 3.0


def estimate_tokens(text: str) -> int:
    return int(len(str(text or "")) / CHARS_PER_TOKEN) + 1


def _docs_to_record(corpus: list[dict], docs: list[str]) -> str:
    by_id = {str(item["identifier"]): item for item in corpus}
    parts = []
    for doc_id in docs:
        item = by_id.get(doc_id)
        if item:
            parts.append(f"{item.get('title', '')}. {item.get('abstract', '')}")
    return " ".join(parts)


def run_arm(name: str, search: Callable[[str, int], list[dict]], corpus: list[dict], questions: list[dict], k: int) -> dict[str, Any]:
    tokens = 0
    hits = 0
    started = time.perf_counter()
    for question in questions:
        results = search(question["question"], k)
        if name == "baseline":
            context = _docs_to_record(corpus, [r["doc"] for r in results])
        else:
            context = " ".join(r["text"] for r in results)
        tokens += estimate_tokens(context)
        gold_doc_ids = {g.split("#")[0] for g in question["gold"]}
        found = {r["doc"] for r in results}
        if gold_doc_ids & found:
            hits += 1
    elapsed = time.perf_counter() - started
    total = len(questions)
    answerable = sum(1 for question in questions if question.get("gold"))
    return {
        "arm": name,
        # Вопросы без ответа не должны портить recall: это проверка отказа,
        # а не промах поиска. Иначе метрика смешивает две разные вещи.
        "recall": round(hits / answerable, 4) if answerable else 0.0,
        "answerable": answerable,
        "tokens_per_question": round(tokens / total) if total else 0,
        "ms_per_question": round(1000 * elapsed / total, 2) if total else 0.0,
        "questions": total,
    }


def build() -> dict[str, Any]:
    from evidence_index import build_index

    data = json.loads(DATASET.read_text(encoding="utf-8"))
    corpus, questions = data["corpus"], data["questions"]
    index = build_index(corpus)
    by_id = {str(item["identifier"]): item for item in corpus}

    def baseline(question: str, k: int) -> list[dict]:
        return [{"doc": str(item["identifier"]), "text": ""} for item in corpus[:k]]

    def bm25(question: str, k: int) -> list[dict]:
        out = []
        for chunk_id in index.bm25(question, k):
            chunk = index.by_id[chunk_id]
            out.append({"doc": chunk.doc_id, "text": chunk.text})
        return out

    def hybrid(question: str, k: int) -> list[dict]:
        return [{"doc": hit["id"].split("#")[0], "text": hit["text"]} for hit in index.search(question, top=k)]

    def hybrid_select(question: str, k: int) -> list[dict]:
        return [
            {"doc": hit["id"].split("#")[0], "text": hit["text"]}
            for hit in index.select(question, top=k, budget=6000, max_chunks=6)
        ]

    arms = [
        run_arm("baseline", baseline, corpus, questions, 4),
        run_arm("bm25", bm25, corpus, questions, 4),
        run_arm("hybrid", hybrid, corpus, questions, 4),
        run_arm("hybrid_select_6x6000", hybrid_select, corpus, questions, 4),
    ]
    return {
        "k": 4,
        "questions": len(questions),
        "corpus_records": len(corpus),
        "chunks": len(by_id) and len(index.chunks),
        "chars_per_token_assumption": CHARS_PER_TOKEN,
        "note": "Синтетический набор. Токены оценены по символам, для сравнения вариантов между собой.",
        "arms": arms,
        "not_clinical_advice": True,
    }


def write_csv(report: dict[str, Any], path: Path = CSV_PATH) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["arm", "recall@4", "tokens_per_question", "ms_per_question", "questions", "answerable"])
        for arm in report["arms"]:
            writer.writerow(
                [
                    arm["arm"],
                    arm["recall"],
                    arm["tokens_per_question"],
                    arm["ms_per_question"],
                    arm["questions"],
                    arm["answerable"],
                ]
            )
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Measure retrieval arms")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--no-csv", action="store_true")
    args = parser.parse_args(argv)

    report = build()
    if not args.no_csv:
        write_csv(report)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    print(f"Набор: {report['questions']} вопросов, {report['chunks']} фрагментов")
    print(f"{'вариант':<24}{'recall@4':>10}{'токенов/вопрос':>17}{'мс/вопрос':>12}")
    for arm in report["arms"]:
        print(f"{arm['arm']:<24}{arm['recall']:>10.3f}{arm['tokens_per_question']:>17}{arm['ms_per_question']:>12}")
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(HERE))
    raise SystemExit(main())
