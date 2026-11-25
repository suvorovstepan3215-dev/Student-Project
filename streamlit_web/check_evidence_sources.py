"""Live smoke check for source APIs from the machine where the app will run.

Makes a small, generic query only; never accepts patient-level data.
"""

from __future__ import annotations

import argparse
from datetime import date

from scraper import SOURCES, fetch_source


def main() -> int:
    parser = argparse.ArgumentParser(description="Проверка доступности и базового формата источников навигатора")
    parser.add_argument("--topic", default="diabetes", help="Общий поисковый термин, не данные пациента")
    parser.add_argument("--rows", type=int, default=1, choices=range(1, 4), help="Не больше 3 записей на источник")
    args = parser.parse_args()
    today = date.today()
    start = date(today.year - 5, 1, 1)
    failed = 0
    print(f"Smoke test topic={args.topic!r}, range={start.isoformat()}..{today.isoformat()}")
    print("Тест проверяет соединение, ответ API и нормализацию; это не оценка полноты медицинского поиска.")
    for source_id in SOURCES:
        result = fetch_source(source_id, [args.topic], args.rows, start, today)
        status = result.source_statuses.get(source_id, "unknown")
        hits = len(result)
        print(f"{source_id:16} {status:8} records={hits} warnings={len(result.warnings)} errors={len(result.errors)}")
        if result.errors:
            failed += 1
    print(f"Sources reachable without fatal error: {len(SOURCES) - failed}/{len(SOURCES)}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
