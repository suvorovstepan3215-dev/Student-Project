"""Энкодер для смыслового поиска: multilingual-e5-small.

Один модуль на весь проект. Раньше каждый вызов тащил `hashed_embed` из
`evidence_index` — триграммы, которые ловят форму слова, а не смысл. Здесь
появляется настоящая модель, и все места, где нужен вектор, берут его отсюда.

Почему e5, а не随便 какая модель:
  * `intfloat/multilingual-e5-small` — 384 измерения, ~470 МБ, работает без GPU;
  * обучена на парах «запрос — документ», поэтому понимает перефраз;
  * многоязычная: русский вопрос и английский абстракт попадают в одно
    пространство, а в медицинском корпусе половина источников англоязычная.

Два правила e5, которые нарушать нельзя:

  1. **Префиксы обязательны.** Вопрос кодируется с `"query: "`, документ — с
     `"passage: "`. Без них качество падает: модель обучена именно на такой
     разметке, и «просто текст» для неё — не тот вход, на который она настроена.
  2. **Нормировка.** Векторы приводятся к длине 1 (`normalize_embeddings=True`),
     поэтому косинус — это просто скалярное произведение.

Выбор энкодера — переменная окружения `REFERENCE_EMBEDDER`:

  * `e5` (по умолчанию) — настоящая модель;
  * `hashed` — триграммы, только для машины без модели и для офлайн-тестов.

Тихий откат на триграммы запрещён: если выбрана e5, а её нет, это ошибка с
инструкцией, а не «поиск вроде работает». Молчаливая подмена энкодера — худший
вид деградации: метрики выглядят нормально, а смысловой поиск не работает.
"""

from __future__ import annotations

import os
from typing import Any, Callable, Iterable, Sequence

MODEL_NAME = "intfloat/multilingual-e5-small"
MODEL_DIM = 384
QUERY_PREFIX = "query: "
PASSAGE_PREFIX = "passage: "


class EmbedderNotAvailable(RuntimeError):
    """Модель выбрана, но недоступна. Ошибка с инструкцией, не тихий откат."""


def _hashed(text: str) -> list[float]:
    from evidence_index import hashed_embed

    return hashed_embed(text)


class E5Embedder:
    """Обёртка над sentence-transformers с ленивой загрузкой.

    Модель грузится при первом вызове, а не при импорте: `build_reference.py` и
    тесты, которым энкодер не нужен, не должны ждать полминуты.
    """

    name = MODEL_NAME
    dim = MODEL_DIM

    def __init__(self, model_name: str = MODEL_NAME, *, device: str | None = None):
        self.model_name = model_name
        self.dim = MODEL_DIM
        # CPU по умолчанию — намеренно. `torch 2.15` + `sentence-transformers 3.x`
        # падают с `Cannot copy out of meta tensor`, когда устройство не задано:
        # модель грузится на meta-устройство, а потом переносится через `.to()`.
        # Явный `device="cpu"` убирает этот путь. Переопределяется `E5_DEVICE`.
        self.device = device or os.environ.get("E5_DEVICE") or "cpu"
        self._model: Any = None

    def _load(self) -> Any:
        if self._model is not None:
            return self._model
        try:
            from sentence_transformers import SentenceTransformer
        except ImportError as exc:  # pragma: no cover - зависит от окружения
            raise EmbedderNotAvailable(
                "Не установлен sentence-transformers. Установите:\n"
                "  .venv\\Scripts\\python.exe -m pip install -r requirements.txt\n"
                "Либо переключитесь на триграммы: set REFERENCE_EMBEDDER=hashed"
            ) from exc
        try:
            try:
                self._model = SentenceTransformer(self.model_name, device=self.device)
            except NotImplementedError:
                # Вторая попытка: старые версии кладут веса на meta-устройство.
                # `low_cpu_mem_usage=False` отключает этот путь загрузки.
                self._model = SentenceTransformer(
                    self.model_name,
                    device=self.device,
                    model_kwargs={"low_cpu_mem_usage": False},
                )
        except Exception as exc:  # noqa: BLE001 - сеть, кэш, права
            raise EmbedderNotAvailable(
                f"Не удалось загрузить модель {self.model_name}: {type(exc).__name__}: {exc}\n"
                "Первая загрузка требует интернета (~470 МБ). Проверьте сеть или\n"
                "укажите локальную папку: set E5_MODEL_DIR=C:\\models\\multilingual-e5-small"
            ) from exc
        return self._model

    # ---- уровни ниже подставляют префикс сами ----
    def embed_query(self, text: str) -> list[float]:
        return self.embed_queries([text])[0]

    def embed_passage(self, text: str) -> list[float]:
        return self.embed_passages([text])[0]

    def embed_queries(self, texts: Sequence[str]) -> list[list[float]]:
        return self._encode([QUERY_PREFIX + str(t or "") for t in texts])

    def embed_passages(self, texts: Sequence[str]) -> list[list[float]]:
        return self._encode([PASSAGE_PREFIX + str(t or "") for t in texts])

    def _encode(self, prepared: list[str]) -> list[list[float]]:
        model = self._load()
        vectors = model.encode(
            prepared,
            normalize_embeddings=True,   # длина 1 → косинус = скалярное произведение
            convert_to_numpy=True,
            show_progress_bar=False,
            batch_size=32,
        )
        return [[float(x) for x in row] for row in vectors]


class HashedEmbedder:
    """Триграммы. Только для офлайн-тестов и машины без модели."""

    name = "hashed-trigram"
    dim = 256

    def embed_query(self, text: str) -> list[float]:
        return _hashed(text)

    def embed_passage(self, text: str) -> list[float]:
        return _hashed(text)

    def embed_queries(self, texts: Sequence[str]) -> list[list[float]]:
        return [_hashed(t) for t in texts]

    def embed_passages(self, texts: Sequence[str]) -> list[list[float]]:
        return [_hashed(t) for t in texts]


_CACHE: dict[str, Any] = {}


def resolve(name: str | None = None) -> Any:
    """Вернуть энкодер по имени. По умолчанию — переменная окружения или e5."""
    key = (name or os.environ.get("REFERENCE_EMBEDDER") or "e5").strip().lower()
    if key in _CACHE:
        return _CACHE[key]
    if key in {"hashed", "trigram", "trigrams"}:
        encoder: Any = HashedEmbedder()
    elif key in {"e5", "e5-small", "multilingual-e5-small"}:
        model_dir = os.environ.get("E5_MODEL_DIR") or MODEL_NAME
        encoder = E5Embedder(model_dir)
    else:
        raise EmbedderNotAvailable(
            f"Неизвестный энкодер «{key}». Допустимо: e5, hashed."
        )
    _CACHE[key] = encoder
    return encoder


def embed_query(text: str) -> list[float]:
    return resolve().embed_query(text)


def embed_passage(text: str) -> list[float]:
    return resolve().embed_passage(text)


def embed_documents(texts: Iterable[str]) -> list[list[float]]:
    """Пакетная кодировка документов: одна загрузка весов на всю базу."""
    return resolve().embed_passages(list(texts))


def describe() -> dict[str, Any]:
    """Что реально используется — для интерфейса и трассы."""
    encoder = resolve()
    return {"name": encoder.name, "dim": encoder.dim}


def is_available() -> tuple[bool, str]:
    """Можно ли запускать выбранный энкодер. Возвращает (да/нет, причина)."""
    try:
        encoder = resolve()
    except EmbedderNotAvailable as exc:
        return False, str(exc)
    if isinstance(encoder, HashedEmbedder):
        return True, "триграммы (осознанный офлайн-режим)"
    try:
        encoder.embed_query("проверка")
    except EmbedderNotAvailable as exc:
        return False, str(exc)
    return True, f"модель {encoder.name}, {encoder.dim} измерений"


def as_embed_function(kind: str = "passage") -> Callable[[str], list[float]]:
    """Функция одного аргумента для `HybridIndex(embed=...)`.

    `HybridIndex` кодирует одним вызовом и документы, и запросы. Это неточно:
    e5 различает префиксы. Для документов берём `passage`, для запроса —
    `as_embed_function("query")`.
    """
    encoder = resolve()
    return encoder.embed_query if kind == "query" else encoder.embed_passage
