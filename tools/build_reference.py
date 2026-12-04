"""Собрать базу справочника: нарезать корпус и сложить векторы в SQLite.

Запуск из корня репозитория:
    .venv/bin/python tools/build_reference.py            (Linux/macOS)
    .venv\\Scripts\\python.exe tools\\build_reference.py    (Windows, cmd)

Печатает, сколько документов, фрагментов и отозванных редакций попало в базу, и
самопроверку: отозванная редакция находится поиском, но в выдачу не попадает.
Это требование итоговой работы, поэтому проверка стоит в сборке, а не в голове.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "Лекция_3"))

import reference_chat as reference  # noqa: E402


def main() -> int:
    info = reference.build_index()
    print(f"База справочника: {info['path']}")
    print(f"  документов {info['documents']} · фрагментов {info['fragments']} "
          f"· активных {info['active']} · отозванных {info['retired']}")

    question = "доза метформина при снижении скорости клубочковой фильтрации"
    found = reference.search(question)
    print(f"\nПоиск: «{question}»")
    print(f"  опора {found['max_similarity']} при пороге {found['threshold']} · фрагментов {len(found['hits'])}")
    for hit in found["hits"]:
        print(f"    {hit['similarity']:.3f}  {hit['id']:<22} {hit['year']}/{hit['version']:<8} {hit['title'][:44]}")

    retired = reference.find_retired(question)
    print("\nОтозванные редакции: находятся поиском, в ответ не попадают")
    for item in retired:
        in_answer = any(hit["id"] == item["id"] for hit in found["hits"])
        print(f"    {item['similarity']:.3f}  {item['id']:<22} статус {item['status']:<8} в выдаче: {in_answer}")

    leaked = [item for item in retired if any(hit["id"] == item["id"] for hit in found["hits"])]
    if leaked:
        print("\nОШИБКА: отозванная редакция попала в выдачу")
        return 1
    print("\nПроверка пройдена: устаревшая редакция отфильтрована.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
