"""Почему RAG вернул 0 записей: разбор по шагам, без догадок.

Запускать на своей машине (в песочнице нет доступа к PubMed):

    .venv\\Scripts\\python Лекция_3\\tools\\rag_diagnose.py
    .venv\\Scripts\\python Лекция_3\\tools\\rag_diagnose.py --question "вопрос врача" --months 12

Запускать из корня репозитория: пути к данным и к модулям поиска считаются от
него, а не от текущего каталога.

Печатает ровно то, что произошло: какие понятия распознаны в вопросе, какие
строки ушли в каждый источник, что вернул каждый источник (записи/ошибку/ноль),
сколько записей отсеял фильтр релевантности. Токены моделей не тратятся:
модель не вызывается вообще.

Данные пациентов вводить нельзя: в вопрос идёт только тема поиска.
"""

from __future__ import annotations

import argparse
import sys
from datetime import date, timedelta
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

import evidence_rag  # noqa: E402

DEFAULT_QUESTION = (
    "Что известно о влиянии метформина на сердечно-сосудистые исходы при диабете 2 типа?"
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--question", default=DEFAULT_QUESTION, help="Вопрос так, как его задаёт врач")
    parser.add_argument("--months", type=int, default=24, help="Диапазон дат в месяцах назад (по умолчанию 24)")
    args = parser.parse_args()

    today = date.today()
    date_from = today - timedelta(days=30 * max(1, args.months))
    question = str(args.question).strip()
    print(f"Вопрос: {question}")
    print(f"Диапазон: {date_from.isoformat()} .. {today.isoformat()}\n")

    entities = evidence_rag.detect_drug_entities(question)
    terms = evidence_rag.build_query_terms(question, entities)
    concepts = evidence_rag.concept_groups(question, entities)

    print("1. Распознанные понятия")
    print(f"   препараты: {[e.get('canonical_mnn') for e in entities] or '—'}")
    print(f"   темы:      {concepts.get('topics') or '—'}")
    print("\n2. Строки, которые уйдут в источники (OR внутри источника)")
    for term in terms:
        print(f"   - {term}")
    if not terms:
        print("   НЕТ НИ ОДНОЙ СТРОКИ: поиск не сможет ничего найти.")
        return 2

    print("\n3. Ответ каждого источника")
    literature = evidence_rag._collect_literature(terms, date_from, today, rows=10)
    guidelines = evidence_rag._collect_guidelines(terms, date_from, today, rows=10)
    for label, payload in (("литература", literature), ("каталог КР", guidelines)):
        statuses = payload.get("source_statuses") or {}
        print(f"   {label}: записей {len(payload.get('items') or [])}, статусы {statuses or '—'}")
        for error in (payload.get("errors") or [])[:5]:
            print(f"     ошибка: {error}")
        for warning in (payload.get("warnings") or [])[:3]:
            print(f"     предупреждение: {warning}")

    records = [*(literature.get("items") or []), *(guidelines.get("items") or [])]
    print(f"\n4. Всего записей до фильтра: {len(records)}")
    filtered = evidence_rag.filter_by_concepts(records, concepts)
    records = evidence_rag._dedupe_records(filtered["records"])
    print(f"   после фильтра по понятиям: {len(records)} (отброшено {filtered['dropped']}, "
          f"ослаблен: {'да' if filtered['relaxed'] else 'нет'})")
    for record in records[:5]:
        print(f"   - {str(record.get('title'))[:90]}")

    index = evidence_rag.build_index(records)
    print(f"\n5. Фрагментов в индексе: {len(index.chunks)}")
    fragments = index.select(question, top=8)
    print(f"   попало бы в контекст модели: {len(fragments)}")
    without_text = [
        record for record in records
        if not str(record.get("abstract") or record.get("summary") or "").strip()
    ]
    print(f"   записей без аннотации: {len(without_text)} из {len(records)}")
    if records and not index.chunks:
        print("\nВНИМАНИЕ: записи есть, а фрагментов нет. Это дефект сборки индекса, а не поиска.")
        return 3

    if not records:
        print("\nВывод: записи не вернул ни один источник. Дальше проверять сеть/статусы выше,")
        print("а не формулировку вопроса: формулировка уже разложена на английские понятия.")
        return 1
    if not filtered["kept"]:
        print("\nВывод: источники ответили, но записи не относятся к вопросу. Расширьте тему")
        print("или добавьте синоним препарата; список строк выше показывает, что искали.")
        return 1
    print("\nВывод: поиск работает на этом вопросе. Если в интерфейсе всё равно 0 —")
    print("сверьте диапазон дат и набор выбранных источников с этим прогоном.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
