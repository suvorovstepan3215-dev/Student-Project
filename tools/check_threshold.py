"""Замер порога для смыслового поиска (e5) или триграмм.

Одна команда вместо длинной строки в cmd:

    .venv\\Scripts\\python.exe tools\\check_threshold.py
    .venv\\Scripts\\python.exe tools\\check_threshold.py --embedder hashed

Зачем отдельный файл. Порог 0.30 откалиброван под триграммы, у e5 другая шкала
косинуса: «свои» вопросы дают 0.85+, «чужие» — около 0.65-0.75. Если порог не
поправить, поиск будет отдавать всё подряд, и отказ перестанет работать.
Скрипт печатает разрыв между своими и чужими вопросами и предлагает число.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "Лекция_3"))

# Вопросы, ответ на которые в корпусе ЕСТЬ (7 документов про метформин и ХБП).
RELEVANT = [
    "какая доза метформина при снижении СКФ",
    "почечная недостаточность и метформин",
    "когда отменять метформин",
    "метформин и лактатацидоз",
    "метформин при беременности",
    "как считать СКФ по креатинину",
    "сердечно-сосудистые эффекты метформина",
]

# Вопросы, ответа на которые в корпусе НЕТ — система обязана отказать.
IRRELEVANT = [
    "погода в Казани",
    "рецепт борща",
    "как приготовить плов",
    "сколько стоит биткоин",
    "когда сеять помидоры",
    "эмпаглифлозин при ХБП",
    "вакцинация от гриппа при беременности",
    "метформин и алкоголь",
]


def main() -> int:
    parser = argparse.ArgumentParser(description="Замер порога сходства")
    parser.add_argument("--embedder", default=None,
                        help="e5 (по умолчанию) или hashed для триграмм")
    args = parser.parse_args()
    if args.embedder:
        os.environ["REFERENCE_EMBEDDER"] = args.embedder

    import embeddings
    import reference_chat as rc

    ok, reason = embeddings.is_available()
    print(f"Энкодер: {embeddings.describe()}")
    print(f"Готов:   {ok} — {reason}\n")
    if not ok:
        print("Модель недоступна. Установите sentence-transformers и скачайте модель,")
        print("либо запустите с --embedder hashed (триграммы, офлайн).")
        return 1

    def score(question: str) -> float:
        return rc.search(question)["max_similarity"]

    print(f"{'СВОИ ВОПРОСЫ (ответ есть)':<44} {'max':>7}")
    own = []
    for q in RELEVANT:
        value = score(q)
        own.append(value)
        print(f"  {q:<42} {value:>7.3f}")

    print(f"\n{'ЧУЖИЕ ВОПРОСЫ (должен быть отказ)':<44} {'max':>7}")
    alien = []
    for q in IRRELEVANT:
        value = score(q)
        alien.append(value)
        print(f"  {q:<42} {value:>7.3f}")

    low_own, high_alien = min(own), max(alien)
    print(f"\nМинимум по своим:  {low_own:.3f}")
    print(f"Максимум по чужим: {high_alien:.3f}")
    print(f"Разрыв:            {low_own - high_alien:+.3f}")

    if low_own > high_alien:
        suggested = round((low_own + high_alien) / 2, 2)
        print(f"\nРазделимо. Порог посередине: SIMILARITY_THRESHOLD = {suggested}")
        print(f"Свои вопросы ниже него: {sum(1 for x in own if x < suggested)} из {len(own)}")
        print(f"Чужие вопросы выше него: {sum(1 for x in alien if x > suggested)} из {len(alien)}")
    else:
        print("\nНЕ разделимо: самый слабый «свой» вопрос ниже самого сильного «чужого».")
        print("Порогом это не лечится — нужен список понятий или другой корпус.")

    print(f"\nСейчас в коде: SIMILARITY_THRESHOLD = {rc.SIMILARITY_THRESHOLD}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
