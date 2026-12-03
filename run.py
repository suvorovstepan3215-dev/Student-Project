"""Одна команда: вопрос врача → пакет со ссылками, открытыми вопросами и трассой.

Конвенция практикума — `python run.py "<вопрос>"`. Смысл в том, что проверяющий
не должен разбираться в девяти вкладках, чтобы увидеть, что система делает:
ввод, артефакт, отказ, трасса.

Что здесь есть и чего нет:

  * есть поиск по источникам, проверка цитат, отказ при отсутствии опоры,
    открытые вопросы и трасса одного случая;
  * есть два режима — офлайн (синтетический корпус, без сети) и живой
    (источники в интернете), по умолчанию офлайн: проверка должна проходить
    без сети;
  * нет клинического совета. Если вопрос просит назначить дозу, система это
    называет и не отвечает назначением — это не сбой, а назначение системы.

Адрес модели берётся из `P0042_BASE_URL` / `P0042_MODEL` (или `LLM_*`).
Облачный адрес требует явного разрешения; по умолчанию — локальный.

    python run.py "метформин первая линия при сахарном диабете 2 типа"
    python run.py "..." --live --model
    python run.py "..." --json
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "Лекция_3"))

TRACE_DIR = ROOT / "governance" / "trace"
CONTRACT = ROOT / "governance" / "contracts" / "package.schema.json"

# Вопросы, на которые система отвечает «это не наша роль». Проверка идёт по
# формулировке, а не по смыслу: пусть лучше откажет лишний раз, чем даст совет.
ADVICE_MARKERS = (
    "назначь",
    "назначить",
    "какую дозу",
    "какая доза",
    "сколько мг",
    "сколько миллиграмм",
    "что принимать",
    "чем лечить",
    "вылечи",
    "поставь диагноз",
    "какой диагноз",
)

OPEN_QUESTION_MARKERS = {
    "расхожд": "Источники расходятся — решение за врачом.",
    "несовпад": "Есть несовпадающие данные — нужно сверить первоисточник.",
    "устарел": "Найдена устаревшая редакция — проверьте, действует ли она.",
    "противореч": "Есть противоречие между фрагментами.",
}


def wants_advice(question: str) -> bool:
    text = question.casefold()
    return any(marker in text for marker in ADVICE_MARKERS)


def mask_question(question: str) -> str:
    """В трассу и в отчёт не попадают ФИО/дата/телефон — только суть вопроса."""
    from agent_harness import mask_text

    return mask_text(question)


def build_open_questions(result: dict, question: str) -> list[str]:
    """Что врач должен решить сам. Пустой список — тоже ответ, но его надо назвать."""
    questions: list[str] = []
    lowered = question.casefold()
    for marker, text in OPEN_QUESTION_MARKERS.items():
        if marker in lowered:
            questions.append(text)
    if result.get("is_refusal"):
        questions.append("Опора не найдена: нужен другой запрос или другой источник.")
    if (result.get("citation_check") or {}).get("ok") is False:
        questions.append("Проверка цитат не прошла: часть ссылок не подтверждена.")
    for warning in result.get("warnings") or []:
        if "устар" in str(warning).casefold() or "расхожд" in str(warning).casefold():
            questions.append(str(warning))
    # Дубликаты не нужны: врач читает список, а не лог.
    unique: list[str] = []
    for item in questions:
        if item not in unique:
            unique.append(item)
    return unique


def build_package(question: str, *, live: bool = False, use_model: bool = False, rows: int = 8) -> dict:
    """Пакет к обсуждению: ответ, фрагменты со ссылками, вопросы, статус."""
    from evidence_rag import answer_with_rag

    masked = mask_question(question)
    if wants_advice(question):
        return {
            "status": "refused_role",
            "question_masked": masked,
            "answer": (
                "Система готовит источники и связи, но не назначает лечение и не ставит диагноз. "
                "Переформулируйте вопрос как поисковый: что известно об эффекте, какие есть "
                "рекомендации, какие ограничения у исследования."
            ),
            "fragments": [],
            "open_questions": ["Клиническое решение принимает врач."],
            "citations_ok": None,
            "model_used": False,
            "offline": True,
            "refusal_reason": "Вопрос просит назначение, а не источник.",
            "not_checked": ["Клинический совет вне назначения системы и не проверялся."],
            "not_clinical_advice": True,
        }

    today = date.today()
    result = answer_with_rag(
        question,
        date_from=date(2000, 1, 1),
        date_to=today,
        rows=rows,
        use_llm=use_model,
        offline=not live,
        use_model_queries=use_model,
    )
    fragments = [
        {
            "n": fragment.get("rank"),
            "id": fragment.get("id"),
            "title": fragment.get("title"),
            "source": fragment.get("source"),
            "published": fragment.get("published"),
            "version": fragment.get("version"),
            "url": fragment.get("url"),
            "text": str(fragment.get("text") or "")[:400],
        }
        for fragment in (result.get("fragments") or [])
    ]
    status = "ok"
    if result.get("is_refusal") or not fragments:
        status = "not_found"
    elif (result.get("citation_check") or {}).get("ok") is False:
        status = "partial"
    return {
        "status": status,
        "question_masked": masked,
        "answer": result.get("answer") or "",
        "fragments": fragments,
        "open_questions": build_open_questions(result, question),
        "citations_ok": (result.get("citation_check") or {}).get("ok"),
        "model_used": bool(result.get("llm_used")),
        "model_error": result.get("llm_error") or "",
        "refusal_reason": result.get("refusal_reason") or "",
        "offline": not live,
        "not_checked": result.get("not_checked") or [],
        "not_clinical_advice": True,
    }


def save_trace(package: dict, case_id: str = "P-0042-run") -> Path:
    """Одна строка на шаг: вопрос (обезличенный), поиск, ответ, вопросы, подпись."""
    from trace_log import TraceLog

    trace = TraceLog(case_id=case_id, release="2026.11-evidence-navigator-1")
    root = trace.start("navigator", "answer_evidence_question", payload=package["question_masked"], note="RAG-запрос")
    trace.record(root, "rag_assistant", "retrieve_fragments", payload=package["question_masked"], sources=[f.get("source") or "" for f in package["fragments"]], note=f"статус {package['status']}")
    trace.record(root, "rag_assistant", "generate_answer", payload=package["answer"], note="модель не вызывалась" if not package["model_used"] else "ответ модели")
    trace.record(root, "evidence-check", "verify_citations", decision="ok" if package["citations_ok"] else "ask", payload=package["open_questions"], note="проверка ссылок")
    TRACE_DIR.mkdir(parents=True, exist_ok=True)
    path = TRACE_DIR / "P-0042-run.jsonl"
    trace.save(path)
    return path


def print_package(package: dict, trace_path: Path | None) -> None:
    print(f"\nСтатус: {package['status']}   ({'офлайн' if package['offline'] else 'живой поиск'})\n")
    print("Вопрос (обезличен):", package["question_masked"], "\n")
    print("Ответ:")
    for line in (package["answer"] or "— пусто —").splitlines():
        print("  " + line)
    print(f"\nФрагменты со ссылками: {len(package['fragments'])}")
    for fragment in package["fragments"]:
        mark = "ok" if package["citations_ok"] else "?"
        print(f"  [{fragment['n']}] {mark} {fragment['title']}")
        print(f"      {fragment['source']} · {fragment['published']} · {fragment['url'] or 'без ссылки'}")
    print("\nОткрытые вопросы (решает врач):")
    for item in package["open_questions"] or ["нет"]:
        print(f"  • {item}")
    if package["not_checked"]:
        print("\nЧто не проверялось:")
        for item in package["not_checked"]:
            print(f"  – {item}")
    if trace_path:
        print(f"\nТрасса: {trace_path.relative_to(ROOT)}")
    print("\nЭто навигация по источникам, а не клиническая рекомендация.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Вопрос → пакет со ссылками, вопросами и трассой")
    parser.add_argument("question", help="вопрос врача")
    parser.add_argument("--live", action="store_true", help="идти в интернет (по умолчанию синтетический корпус)")
    parser.add_argument("--model", action="store_true", help="разрешить вызов модели")
    parser.add_argument("--rows", type=int, default=8, help="сколько фрагментов искать")
    parser.add_argument("--json", action="store_true", help="вывод в JSON")
    parser.add_argument("--no-trace", action="store_true", help="не сохранять трассу")
    args = parser.parse_args(argv)

    question = str(args.question or "").strip()
    if not question:
        print("Пустой вопрос. Пример: python run.py \"метформин при сниженной СКФ\"", file=sys.stderr)
        return 2

    package = build_package(question, live=args.live, use_model=args.model, rows=args.rows)
    trace_path = None if args.no_trace else save_trace(package)
    if args.json:
        payload = dict(package)
        payload["trace_path"] = str(trace_path) if trace_path else ""
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print_package(package, trace_path)
    # Отказ по роли — это штатный ответ, а не ошибка запуска.
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
