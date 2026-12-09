"""Local retrieval layer: chunking, hybrid search (BM25 + dense), RRF, budget select.

Why this exists: the navigator used to hand the LLM whole abstracts ranked by the
upstream API. That wastes the context window and hides which fragment actually
supported the sentence. Here each fragment becomes a citable unit with its own
id, source, version/date and provenance, and retrieval is measured (recall@k)
instead of assumed.

Dense retrieval uses the local multilingual E5 encoder. Its model weights
must be available locally, or downloaded on first use.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Sequence

WORD = re.compile(r"[\w\-]+", re.UNICODE)
SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-ZА-ЯЁ0-9«(])")

MIN_CHUNK_CHARS = 80
MAX_CHUNK_CHARS = 700

# Статусы редакции: только они управляют тем, попадает ли фрагмент в контекст.
# Раньше полем `status` считался любой одноимённый ключ, а конвейер поиска
# кладёт туда человеческую подпись («Резюме готово; почта выключена»). Из-за
# этого в индекс не попадал НИ ОДИН фрагмент: врач видел «Записей найдено 54,
# фрагментов в индексе 0» и пустой ответ при непустой выдаче.
ACTIVE_STATUSES = {"active", "активна", "действует", "действующая"}
RETIRED_STATUSES = {
    "retired",
    "superseded",
    "archived",
    "outdated",
    "withdrawn",
    "архив",
    "архивная",
    "устарела",
    "устаревшая",
    "отозвана",
    "заменена",
}


def edition_status(item: dict[str, Any]) -> str:
    """Статус редакции записи, а не состояние обработки.

    ``status`` — перегруженное поле: конвейер пишет в него «Резюме готово…», а
    индекс ждёт «active/retired». Считаем статусом редакции только известное
    значение; всё остальное означает «статус не указан» и запись активна.
    """
    candidates = (
        item.get("edition_status"),
        item.get("status"),
        item.get("registry_status"),
    )
    for value in candidates:
        text = str(value or "").strip().casefold()
        if text in ACTIVE_STATUSES or text in RETIRED_STATUSES:
            return text
    return "active"


def is_active_record(item: dict[str, Any]) -> bool:
    return edition_status(item) not in RETIRED_STATUSES


def tokens(text: str) -> list[str]:
    """Language-agnostic normalization: lowercase, first 6 characters of each word.

    Truncating the stem is a cheap way to make Russian inflection collide
    ("метформина"/"метформином") without a morphological dictionary.
    """
    return [w[:6] for w in WORD.findall(str(text or "").lower())][:400]


def _split_sentences(text: str) -> list[str]:
    parts = [p.strip() for p in SENTENCE.split(str(text or "")) if p.strip()]
    return parts or [str(text or "").strip()]


@dataclass
class Chunk:
    """One citable fragment with everything needed to verify it."""

    id: str
    text: str
    doc_id: str
    title: str
    source: str
    url: str = ""
    published: str = ""
    version: str = ""
    provenance: str = ""
    status: str = "active"
    kind: str = "abstract"

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "text": self.text,
            "doc_id": self.doc_id,
            "title": self.title,
            "source": self.source,
            "url": self.url,
            "published": self.published,
            "version": self.version,
            "provenance": self.provenance,
            "status": self.status,
            "kind": self.kind,
        }


def chunk_document(
    item: dict[str, Any],
    *,
    max_chars: int = MAX_CHUNK_CHARS,
    min_chars: int = MIN_CHUNK_CHARS,
) -> list[Chunk]:
    """Split one evidence record into sentence-aligned fragments.

    Sentences are never cut mid-way, and a fragment keeps its parent document id
    plus version/date, so a citation can always be traced back to the record.
    """
    # A citation needs a stable target. A title is not one: titles repeat and change,
    # so a record without identifier/url cannot be cited and is skipped.
    doc_id = str(item.get("identifier") or item.get("url") or "").strip()
    if not doc_id:
        return []
    title = str(item.get("title") or "Без названия").strip()
    body = str(item.get("abstract") or item.get("summary") or item.get("fragment") or "").strip()
    if not body:
        body = title
    source = str(item.get("source") or "").strip()
    published = str(item.get("published") or "").strip()
    version = str(item.get("version") or item.get("edition") or published).strip()
    provenance = str(item.get("provenance") or item.get("provenance_notice") or "").strip()
    status = edition_status(item)

    sentences = _split_sentences(body)
    groups: list[str] = []
    current = ""
    for sentence in sentences:
        candidate = f"{current} {sentence}".strip()
        if current and len(candidate) > max_chars:
            groups.append(current)
            current = sentence
        else:
            current = candidate
    if current:
        groups.append(current)

    merged: list[str] = []
    for group in groups:
        if merged and len(group) < min_chars:
            merged[-1] = f"{merged[-1]} {group}".strip()
        else:
            merged.append(group)

    chunks = []
    for index, text in enumerate(merged):
        chunks.append(
            Chunk(
                id=f"{doc_id}#{index + 1}",
                text=text,
                doc_id=doc_id,
                title=title,
                source=source,
                url=str(item.get("url") or ""),
                published=published,
                version=version,
                provenance=provenance,
                status=status,
                kind="guideline_metadata" if source == "minzdrav" else "abstract",
            )
        )
    return chunks


def rrf(rankings: Iterable[Sequence[str]], k: int = 60) -> list[str]:
    """Reciprocal Rank Fusion: sum of 1/(k + rank) over rankings."""
    score: dict[str, float] = {}
    for ranking in rankings:
        for rank, doc_id in enumerate(ranking, start=1):
            score[doc_id] = score.get(doc_id, 0.0) + 1.0 / (k + rank)
    return sorted(score, key=lambda key: (-score[key], key))


# Служебные слова вопроса. Без них покрытие считается по «как», «что», «при»
# и всегда оказывается высоким — метрика становится бесполезной.
QUESTION_STOPWORDS = {
    "как", "какой", "какие", "какая", "что", "чем", "при", "для", "про", "или",
    "есть", "быть", "можно", "нужно", "надо", "ли", "же", "бы", "это", "все",
    "каков", "какова", "почему", "когда", "где", "сколько", "the", "and", "for",
    "with", "what", "how", "why", "when", "which", "does", "did", "was", "were",
}


def _query_terms(query: str) -> set[str]:
    """Содержательные термины запроса для оценки покрытия."""
    return {
        stem
        for stem in tokens(query)
        if len(stem) >= 4 and stem not in QUESTION_STOPWORDS and not stem.isdigit()
    }


class HybridIndex:
    """In-memory BM25 + dense index over chunks, with version-aware filtering."""

    def __init__(
        self,
        chunks: Iterable[Chunk | dict[str, Any]],
        *,
        embed: Callable[[str], list[float]] | None = None,
        query_embed: Callable[[str], list[float]] | None = None,
    ):
        self.chunks: list[Chunk] = [
            c if isinstance(c, Chunk) else Chunk(**{k: v for k, v in c.items() if k in Chunk.__annotations__})
            for c in chunks
        ]
        # Плотная часть — настоящая модель (`embeddings.resolve()`), multilingual-e5-small.
        # `embed`/`query_embed` остаются для тестов и офлайн-режима.
        if embed is None or query_embed is None:
            import embeddings as _embeddings

            encoder = _embeddings.resolve()
            embed = embed or encoder.embed_passage
            query_embed = query_embed or encoder.embed_query
        self.embed = embed
        self.query_embed = query_embed
        self.by_id = {c.id: c for c in self.chunks}
        self._tf = {c.id: Counter(tokens(f"{c.title} {c.text}")) for c in self.chunks}
        self._len = {cid: sum(tf.values()) for cid, tf in self._tf.items()}
        self._avg = (sum(self._len.values()) / len(self._len)) if self._len else 0.0
        self._df: Counter = Counter(t for tf in self._tf.values() for t in tf)
        self._vec = {c.id: self.embed(f"{c.title} {c.text}") for c in self.chunks}

    # ---------- individual scorers ----------
    def bm25(self, query: str, top: int, k1: float = 1.5, b: float = 0.75) -> list[str]:
        n = len(self.chunks)
        scores: dict[str, float] = {}
        for cid, tf in self._tf.items():
            total = 0.0
            for term in tokens(query):
                if term in tf:
                    idf = math.log(1 + (n - self._df[term] + 0.5) / (self._df[term] + 0.5))
                    denom = tf[term] + k1 * (1 - b + b * self._len[cid] / (self._avg or 1))
                    total += idf * tf[term] * (k1 + 1) / (denom or 1)
            if total > 0:
                scores[cid] = total
        return sorted(scores, key=lambda key: (-scores[key], key))[:top]

    def dense(self, query: str, top: int) -> list[str]:
        # Вопрос — с префиксом `query: `, документы — с `passage: ` (требование e5).
        q = self.query_embed(query)
        sims = {cid: sum(a * b for a, b in zip(q, vec, strict=False)) for cid, vec in self._vec.items()}
        return sorted(sims, key=lambda key: (-sims[key], key))[:top]

    # ---------- combined ----------
    def active_ids(self) -> set[str]:
        """Retired/superseded fragments never enter the context."""
        return {c.id for c in self.chunks if is_active_record({"status": c.status})}

    def search(
        self,
        query: str,
        *,
        top: int = 8,
        include_status: bool = False,
    ) -> list[dict[str, Any]]:
        """Hybrid search with RRF fusion, returning scored chunk payloads."""
        if not self.chunks:
            return []
        allowed = {c.id for c in self.chunks} if include_status else self.active_ids()
        pool = max(top * 4, 20)
        lexical = [cid for cid in self.bm25(query, pool) if cid in allowed]
        semantic = [cid for cid in self.dense(query, pool) if cid in allowed]
        fused = [cid for cid in rrf([lexical, semantic]) if cid in allowed][:top]
        lex_rank = {cid: i for i, cid in enumerate(lexical, start=1)}
        sem_rank = {cid: i for i, cid in enumerate(semantic, start=1)}
        results = []
        for cid in fused:
            chunk = self.by_id[cid]
            results.append(
                {
                    **chunk.as_dict(),
                    "rank": len(results) + 1,
                    "bm25_rank": lex_rank.get(cid),
                    "dense_rank": sem_rank.get(cid),
                    "retrieval": "hybrid_rrf",
                }
            )
        return results

    def similarities(self, query: str, ids: Sequence[str]) -> dict[str, float]:
        """Cosine similarity for each requested chunk, with one query encoding."""
        if not ids:
            return {}
        vector = self.query_embed(query)
        norm = math.sqrt(sum(x * x for x in vector)) or 1.0
        scores = {}
        for cid in ids:
            stored = self._vec.get(cid)
            if stored is None or len(stored) != len(vector):
                raise ValueError("Размерности векторов запроса и фрагмента не совпадают.")
            other_norm = math.sqrt(sum(x * x for x in stored)) or 1.0
            scores[cid] = sum(a * b for a, b in zip(vector, stored, strict=True)) / (norm * other_norm)
        return scores

    def similarity(self, query: str, ids: Sequence[str] | None = None) -> float:
        """Максимальный косинус запроса к указанным фрагментам.

        Отдельно от `coverage`: покрытие считает совпадение слов, а это —
        смысловую близость по энкодеру. Нужно, чтобы решение об отказе
        опиралось не только на лексику: врач спрашивает «есть ли ответ по
        смыслу», а не «совпали ли слова».
        """
        if not self._vec:
            return 0.0
        pool = ids if ids is not None else list(self._vec)
        vector = self.query_embed(query)
        best = 0.0
        for cid in pool:
            stored = self._vec.get(cid)
            if not stored or len(stored) != len(vector):
                continue
            dot = sum(a * b for a, b in zip(vector, stored, strict=False))
            # Векторы e5 нормированы, но деление оставлено как страховка:
            # без него значение может выйти за 1 и порог станет бессмысленным.
            na = math.sqrt(sum(a * a for a in vector)) or 1.0
            nb = math.sqrt(sum(b * b for b in stored)) or 1.0
            best = max(best, dot / (na * nb))
        return round(best, 4)

    def coverage(self, query: str, ids: Sequence[str] | None = None) -> float:
        """Доля содержательных терминов запроса, найденных в указанных фрагментах.

        Зачем это нужно. Гибридный поиск всегда возвращает top-k: если в корпусе
        нет ответа, он всё равно вернёт «лучшие из плохих», и врач получит
        уверенную выдачу по вопросу, которого источник не касается. Покрытие —
        проверяемая величина: она говорит, сколько запроса вообще отражено в
        найденном, и на ней можно построить честный отказ.
        """
        terms = _query_terms(query)
        if not terms:
            return 0.0
        pool = ids if ids is not None else [hit["id"] for hit in self.search(query, top=8)]
        haystack = " ".join(
            tokens(f"{self.by_id[cid].title} {self.by_id[cid].text}") == [] or f"{self.by_id[cid].title} {self.by_id[cid].text}".lower()
            for cid in pool
            if cid in self.by_id
        )
        found = sum(1 for term in terms if term in haystack)
        return round(found / len(terms), 3)

    def select(
        self,
        query: str,
        *,
        top: int = 8,
        budget: int = 4000,
        max_chunks: int = 12,
    ) -> list[dict[str, Any]]:
        """Take the best fragments while the character budget allows."""
        picked: list[dict[str, Any]] = []
        used = 0
        # `top` is the relevance cut-off, `max_chunks` the size cap; honouring only
        # the second one silently sent far more context to the model than asked.
        limit = min(top, max_chunks)
        for hit in self.search(query, top=limit):
            cost = len(hit["text"])
            if used + cost > budget:
                continue
            picked.append(hit)
            used += cost
            if len(picked) >= limit:
                break
        if not picked:
            # Never hand the caller an empty context when retrieval did find something:
            # truncating a fragment silently would be worse than exceeding the budget once.
            best = self.search(query, top=1)
            if best:
                picked = best
        return picked


def build_index(items: Iterable[dict[str, Any]], *, include_retired: bool = False) -> HybridIndex:
    """Chunk every record and build one index over the whole result set."""
    chunks: list[Chunk] = []
    for item in items:
        for chunk in chunk_document(item):
            if not include_retired and not is_active_record({"status": chunk.status}):
                continue
            chunks.append(chunk)
    return HybridIndex(chunks)


# --------------------------------------------------------------------------
# Citation checking: does the answer only cite fragments it was actually given?
# --------------------------------------------------------------------------
CITATION = re.compile(r"\[(\d{1,3})\]")


def check_citations(answer: str, allowed_ids: Sequence[int]) -> dict[str, Any]:
    """Return unknown citations (hallucinated refs) and sentences without support.

    A citation like [3] is valid only if fragment 3 was in the supplied context.
    A sentence with no citation is not necessarily wrong, but it is not traceable
    to the evidence, so the UI marks it instead of trusting it.
    """
    allowed = {int(x) for x in allowed_ids}
    cited = {int(m) for m in CITATION.findall(str(answer or ""))}
    unknown = sorted(cited - allowed)
    sentences = [s.strip() for s in _split_sentences(answer) if s.strip()]
    uncited = [s for s in sentences if not CITATION.search(s)]
    return {
        "unknown": unknown,
        "uncited": uncited,
        "cited": sorted(cited),
        "allowed": sorted(allowed),
        "ok": not unknown,
        "coverage": round((len(sentences) - len(uncited)) / len(sentences), 3) if sentences else 0.0,
    }


# --------------------------------------------------------------------------
# Retrieval metric used on a labelled set (lecture 8 style, but our corpus)
# --------------------------------------------------------------------------
def recall_at_k(
    index: HybridIndex,
    questions: Sequence[dict[str, Any]],
    k: int = 4,
    *,
    hybrid: bool = True,
) -> dict[str, Any]:
    """Fraction of questions whose gold chunk appears in the top-k.

    Each question needs `question` and `gold` (a list of chunk ids). If several
    gold ids are given, a question counts as a hit when any of them is found.
    """
    if k < 1:
        raise ValueError("k должно быть >= 1.")
    per_question: dict[str, float] = {}
    misses: list[str] = []
    for question in questions:
        gold = [str(g) for g in question.get("gold") or []]
        qid = str(question.get("id") or question.get("question") or "")
        if not gold:
            continue
        if hybrid:
            found = [hit["id"] for hit in index.search(str(question.get("question") or ""), top=k)]
        else:
            found = index.bm25(str(question.get("question") or ""), k)
        hit = any(g in found for g in gold)
        per_question[qid] = 1.0 if hit else 0.0
        if not hit:
            misses.append(qid)
    total = len(per_question)
    return {
        "k": k,
        "questions": total,
        "recall": round(sum(per_question.values()) / total, 4) if total else 0.0,
        "misses": misses,
        "per_question": per_question,
    }
