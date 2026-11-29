"""Карта противоречий: где источники расходятся по одному и тому же вопросу.

Зачем это отдельный модуль, а не «ещё один фильтр». Поиск отвечает на вопрос
«где написано». Врачу чаще нужен ответ на другой вопрос: «а они согласны?».
Два источника по теме — это ещё не доказательство; два источника, которые
говорят противоположное, — это клинически значимый факт, и его нельзя прятать
в общем списке из двадцати ссылок.

Принципы, которые здесь соблюдаются буквально:

* **Противоречие — это пара утверждений, а не пара статей.** Мы показываем две
  цитаты рядом и только потом — названия работ.
* **Направление определяется по лексике, названной заранее.** Никакой модели:
  если правило не сработало, пара честно помечается `direction: unknown` и
  показывается как неопределённость, а не как противоречие.
* **Нет данных — нет вывода.** Тема без полярных утверждений не попадает в карту
  вовсе. Пустой список означает «в этих фрагментах расхождений не найдено»,
  а не «источники согласны».
* **Порог разрешимости.** Если работы различаются популяцией, дизайном или
  сравнением, расхождение объяснимо, и это пишется прямо. Такой паре присваивается
  `resolution: explained`; врач видит причину, а не только конфликт.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Sequence

# Русские темы в синтетических КР и английские в литературе: тема связывает
# фрагменты по языку независимо. Список курируемый и не претендует на полноту.
TOPICS: list[dict[str, Any]] = [
    {
        "id": "metformin-cv",
        "label": "Метформин и сердечно-сосудистые исходы",
        "ru": ["метформин"],
        "en": ["metformin"],
        "outcome_ru": ["сердечно-сосудист"],
        "outcome_en": ["cardiovascular", "major adverse cardiovascular"],
    },
    {
        "id": "vitamin-d-falls",
        "label": "Витамин D и падения",
        "ru": ["витамин d", "витамина d", "витамином d", "колекальциферол"],
        "en": ["vitamin d", "cholecalciferol"],
        "outcome_ru": ["падени"],
        "outcome_en": ["fall", "falls"],
    },
    {
        "id": "omega3-af",
        "label": "Омега-3 и фибрилляция предсердий",
        "ru": ["омега-3", "омега 3"],
        "en": ["omega-3", "omega 3", "fatty acid"],
        "outcome_ru": ["фибрилляц", "мерцательн"],
        "outcome_en": ["atrial fibrillation"],
    },
    {
        "id": "sodium-hf",
        "label": "Ограничение натрия при сердечной недостаточности",
        "ru": ["натри", "соль"],
        "en": ["sodium", "salt"],
        "outcome_ru": ["сердечной недостаточност", "госпитализац"],
        "outcome_en": ["heart failure", "hospitalization"],
    },
    {
        "id": "sglt2-renal",
        "label": "Ингибиторы SGLT2 и функция почек",
        "ru": ["sglt2", "эмпаглифлозин", "дапаглифлозин"],
        "en": ["sglt2", "empagliflozin", "dapagliflozin"],
        "outcome_ru": ["почечн", "клубочков"],
        "outcome_en": ["renal", "kidney", "glomerular"],
    },
]

# Направление. Списки намеренно короткие и проверяемые глазами: расширять их
# «на всякий случай» опаснее, чем оставить пропуск. Порядок важен — отрицание
# проверяется первым, иначе «did not reduce» прочитается как «reduce».
NEGATIVE = [
    r"\bdid not\b",
    r"\bwas not\b",
    r"\bwere not\b",
    r"\bno significant\b",
    r"\bnot significantly\b",
    r"\bnot supported\b",
    r"\bno reduction\b",
    r"\bnot reduce\b",
    r"\bnot associated\b",
    r"\bno difference\b",
    r"\bdid not differ\b",
    r"\bне сниж",
    r"\bне сниж\w* частот",
    r"\bне уменьш",
    r"\bне выявлен",
    r"\bне различал",
    r"\bне поддержива",
    r"\bбез значимых различий",
]
POSITIVE = [
    r"\breduced\b",
    r"\breduces\b",
    r"\breduction\b",
    r"\blower(?:ed)?\b",
    r"\bimprov(?:ed|es)\b",
    r"\bassociated with (?:fewer|lower)\b",
    r"\bсниж",
    r"\bуменьш",
    r"\bрекомендован",
    r"\bрекомендуется",
    r"\badvised\b",
]
INCREASED_RISK_MARKERS = ("increased risk", "higher risk", "повышен", "увеличива")

# Текст, который сам признаёт неопределённость, не является утверждением о
# направлении эффекта. Без этого фильтра комментарий «широко рекомендуется, но
# доказательства ограничены» попадал в противоречия как «польза».
UNCERTAINTY = [
    r"evidence is limited",
    r"evidence is inconsistent",
    r"remains? uncertain",
    r"uncertainty",
    r"not established",
    r"may depend",
    r"may partly reflect",
    r"cannot estimate",
    r"cannot establish",
    r"should acknowledge",
    r"доказательства ограничены",
    r"неопредел",
]

# Причины, по которым расхождение объяснимо. Это не оправдание, а факт,
# который врач должен увидеть: «противоречие» и «разные популяции» — разное.
DESIGN_MARKERS = {
    "placebo_comparator": [r"compared with placebo", r"versus placebo", r"против плацебо"],
    "active_comparator": [r"active comparator", r"than among users of", r"compared with active"],
    "deficiency_selected": [r"documented vitamin d deficiency", r"with (?:severe )?deficiency", r"not include participants with normal"],
    "unselected_population": [r"not selected for baseline deficiency", r"did not include participants"],
    "observational": [r"observational", r"cohort of", r"confounding"],
    "randomized": [r"randomized trial", r"randomized comparison", r"meta-analysis of \d+ randomized"],
}

# Жанр утверждения и рамка исхода. Это не «дизайн исследования», а то, о чём
# вообще идёт речь: норматив или данные; рецидив или впервые возникшее событие.
GENRE_MARKERS = {
    "guideline": ["клиническая рекомендация"],
    "recurrence": [r"recurrence", r"рецидив"],
    "incidence": [r"incident atrial fibrillation", r"increased risk of atrial fibrillation", r"риск развития"],
}

# Минимальная длина цитаты, чтобы её можно было показать рядом с другой.
MIN_QUOTE_CHARS = 60
MAX_QUOTE_CHARS = 420


@dataclass
class Claim:
    """Одно утверждение источника по теме, с направлением и цитатой."""

    topic_id: str
    doc_id: str
    chunk_id: str
    title: str
    source: str
    url: str
    published: str
    status: str
    direction: str
    quote: str
    quote_en: str = ""
    sentence_index: int = 0
    design: list[str] = field(default_factory=list)
    kind: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "doc_id": self.doc_id,
            "chunk_id": self.chunk_id,
            "title": self.title,
            "source": self.source,
            "url": self.url,
            "published": self.published,
            "status": self.status,
            "direction": self.direction,
            "quote": self.quote,
            "quote_en": self.quote_en,
            "design": list(self.design),
            "kind": self.kind,
        }


@dataclass
class Contradiction:
    """Пара утверждений, расходящихся по одному вопросу."""

    topic_id: str
    topic_label: str
    side_a: Claim
    side_b: Claim
    resolution: str
    explanation: str
    comparable: bool
    score: float

    def as_dict(self, *, index: int = 0) -> dict[str, Any]:
        return {
            "id": f"contradiction:{self.topic_id}:{index}",
            "topic_id": self.topic_id,
            "topic_label": self.topic_label,
            "resolution": self.resolution,
            "explanation": self.explanation,
            "comparable": self.comparable,
            "score": round(self.score, 3),
            "side_a": self.side_a.as_dict(),
            "side_b": self.side_b.as_dict(),
        }


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip().lower().replace("ё", "е")


def _has(text: str, patterns: Iterable[str]) -> bool:
    return any(re.search(pattern, text, flags=re.IGNORECASE) for pattern in patterns)


def _split_sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+(?=[A-ZА-ЯЁ0-9«(])", str(text or ""))
    return [part.strip() for part in parts if part.strip()]


def topic_of(text: str) -> list[dict[str, Any]]:
    """Темы, о которых может идти речь в тексте (тема + исход)."""
    haystack = _norm(text)
    found = []
    for topic in TOPICS:
        anchors = [*topic["ru"], *topic["en"]]
        outcomes = [*topic["outcome_ru"], *topic["outcome_en"]]
        if _has(haystack, anchors) and _has(haystack, outcomes):
            found.append(topic)
    return found


def direction_of(text: str) -> str:
    """Направление утверждения: positive / negative / increased_risk / unknown.

    Отрицание проверяется первым. Если в предложении есть и отрицание, и
    «снижение», побеждает отрицание: «did not reduce» — это отрицание, а не
    снижение. Именно на такой инверсии ошибаются и люди, и модели.
    """
    haystack = _norm(text)
    if _has(haystack, UNCERTAINTY):
        return "unknown"
    negative = _has(haystack, NEGATIVE)
    positive = _has(haystack, POSITIVE)
    increased = _has(haystack, INCREASED_RISK_MARKERS)
    if increased and not negative:
        return "increased_risk"
    if negative and positive:
        # «did not reduce» / «не снижал»: отрицание доминирует.
        return "negative"
    if negative:
        return "negative"
    if positive:
        return "positive"
    return "unknown"


def design_markers(text: str) -> list[str]:
    haystack = _norm(text)
    return [name for name, patterns in DESIGN_MARKERS.items() if _has(haystack, patterns)]


def detect_claims(records: Sequence[dict[str, Any]]) -> list[Claim]:
    """Разобрать записи на утверждения по темам. Отменённые редакции не участвуют."""
    claims: list[Claim] = []
    for record in records:
        status = str(record.get("status") or "active").casefold()
        if status not in {"active", ""}:
            continue
        body = str(record.get("abstract") or record.get("summary") or "")
        title = str(record.get("title") or "")
        if not body:
            continue
        doc_id = str(record.get("identifier") or record.get("url") or "").strip()
        if not doc_id:
            continue
        sentences = _split_sentences(body)
        for topic in topic_of(f"{title}. {body}"):
            for index, sentence in enumerate(sentences):
                lowered = _norm(sentence)
                anchors = [*topic["ru"], *topic["en"]]
                outcomes = [*topic["outcome_ru"], *topic["outcome_en"]]
                if not (_has(lowered, anchors) and _has(lowered, outcomes)):
                    continue
                direction = direction_of(sentence)
                if direction == "unknown":
                    continue
                claims.append(
                    Claim(
                        topic_id=topic["id"],
                        doc_id=doc_id,
                        chunk_id=f"{doc_id}#{index + 1}",
                        title=title,
                        source=str(record.get("source") or ""),
                        url=str(record.get("url") or ""),
                        published=str(record.get("published") or ""),
                        status=status or "active",
                        direction=direction,
                        quote=_trim(sentence),
                        quote_en=_trim(_english_part(sentence)),
                        design=_design_for_record(record, f"{title}. {body}"),
                        kind=str(record.get("kind") or ""),
                    )
                )
                break  # одно утверждение на тему на документ: цитата должна быть одна
    return claims


def _design_for_record(record: dict[str, Any], text: str) -> list[str]:
    """Дизайн + жанр. Жанр берётся из метаданных записи, а не только из слов.

    Клиническая рекомендация — это норматив, а исследование — данные. Если
    определять жанр по тексту, русская КР без слова «исследование» потеряется.
    """
    markers = design_markers(text)
    source = str(record.get("source") or "").casefold()
    kind = str(record.get("kind") or "").casefold()
    if source in {"minzdrav"} or kind in {"guideline", "recommendation"}:
        markers.append("guideline")
    haystack = _norm(text)
    for name, patterns in GENRE_MARKERS.items():
        if name != "guideline" and _has(haystack, patterns):
            markers.append(name)
    return list(dict.fromkeys(markers))


def _trim(text: str) -> str:
    cleaned = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(cleaned) <= MAX_QUOTE_CHARS:
        return cleaned
    cut = cleaned[:MAX_QUOTE_CHARS].rsplit(" ", 1)[0]
    return f"{cut}…"


def _english_part(text: str) -> str:
    """Выделить английское предложение, если запись двуязычна."""
    if re.search(r"[A-Za-z]{4,}", text) and not re.search(r"[А-Яа-яЁё]{4,}", text):
        return re.sub(r"\s+", " ", text).strip()
    return ""


def _opposed(a: str, b: str) -> bool:
    if a == b:
        return False
    if "unknown" in (a, b):
        return False
    return True


def _resolution(a: Claim, b: Claim) -> tuple[str, str, bool]:
    """Совместимы ли два утверждения или расходятся по существу.

    Возвращает (resolution, explanation, comparable). `comparable` — можно ли
    вообще ставить их рядом: если один источник наблюдательный, а другой —
    рандомизированное исследование, это не противоречие, а разный уровень
    доказательности, и путать их нельзя.
    """
    shared = set(a.design) & set(b.design)
    a_design, b_design = set(a.design), set(b.design)

    # Разная рамка исхода: «рецидив» и «впервые возникшее событие» — не одно и то
    # же, и ставить их как противоречие значило бы обмануть врача.
    if ("recurrence" in a_design and "incidence" in b_design) or ("incidence" in a_design and "recurrence" in b_design):
        return (
            "different_outcome",
            "Речь о разных исходах: рецидив у пациентов с уже установленным диагнозом "
            "и впервые возникшее событие в общей популяции. Это не противоречие.",
            False,
        )

    # Норматив против данных — самый клинически значимый случай и он не «объяснён».
    # Проверяем раньше любых объяснений: если рекомендация говорит одно, а данные
    # другое, то «разные компараторы» не отменяют того, что врачу надо решать.
    # Мета-анализ тоже считается данными: он обобщает исследования.
    if ("guideline" in a_design) != ("guideline" in b_design):
        other = b_design if "guideline" in a_design else a_design
        if other & {"randomized", "observational", "active_comparator", "placebo_comparator"}:
            return (
                "normative_vs_data",
                "Клиническая рекомендация формулирует норматив, исследование сообщает данные. "
                "Расхождение норматива и данных требует решения врача, а не усреднения.",
                True,
            )
    if "observational" in a_design and "randomized" in b_design:
        return (
            "explained",
            "Один источник наблюдательный, другой — рандомизированное исследование. "
            "Наблюдательная ассоциация не подтверждает причинность, это разный уровень доказательности.",
            False,
        )
    if "observational" in b_design and "randomized" in a_design:
        return (
            "explained",
            "Один источник наблюдательный, другой — рандомизированное исследование. "
            "Наблюдательная ассоциация не подтверждает причинность, это разный уровень доказательности.",
            False,
        )
    if "placebo_comparator" in a_design and "active_comparator" in b_design:
        return (
            "explained",
            "Разные компараторы: одно утверждение относится к сравнению с плацебо, другое — "
            "с активной терапией. На фоне современного лечения эффект может не воспроизводиться.",
            True,
        )
    if "placebo_comparator" in b_design and "active_comparator" in a_design:
        return (
            "explained",
            "Разные компараторы: одно утверждение относится к сравнению с плацебо, другое — "
            "с активной терапией. На фоне современного лечения эффект может не воспроизводиться.",
            True,
        )
    if "deficiency_selected" in a_design and "unselected_population" in b_design:
        return (
            "explained",
            "Разные популяции: в одном исследовании участвовали только пациенты с "
            "подтверждённым дефицитом, в другом — без отбора по исходному уровню. "
            "Эффект у дефицита и в общей популяции может различаться.",
            True,
        )
    if "deficiency_selected" in b_design and "unselected_population" in a_design:
        return (
            "explained",
            "Разные популяции: в одном исследовании участвовали только пациенты с "
            "подтверждённым дефицитом, в другом — без отбора по исходному уровню. "
            "Эффект у дефицита и в общей популяции может различаться.",
            True,
        )
    if shared:
        return (
            "substantive",
            "Сопоставимые по дизайну источники расходятся в направлении эффекта. "
            "Это содержательное расхождение, а не разница популяций.",
            True,
        )
    return (
        "unexplained",
        "Расхождение в направлении эффекта; объясняющей разницы в дизайне не найдено. "
        "Читать как неопределённость, а не как доказанный конфликт.",
        True,
    )


def find_contradictions(records: Sequence[dict[str, Any]], *, limit: int = 20) -> list[Contradiction]:
    """Найти пары противоположных утверждений по каждой теме."""
    claims = detect_claims(records)
    by_topic: dict[str, list[Claim]] = {}
    for claim in claims:
        by_topic.setdefault(claim.topic_id, []).append(claim)

    contradictions: list[Contradiction] = []
    labels = {topic["id"]: topic["label"] for topic in TOPICS}
    for topic_id, topic_claims in by_topic.items():
        for i, left in enumerate(topic_claims):
            for right in topic_claims[i + 1 :]:
                if left.doc_id == right.doc_id:
                    continue
                if not _opposed(left.direction, right.direction):
                    continue
                resolution, explanation, comparable = _resolution(left, right)
                score = _score(resolution, left, right)
                contradictions.append(
                    Contradiction(
                        topic_id=topic_id,
                        topic_label=labels.get(topic_id, topic_id),
                        side_a=left,
                        side_b=right,
                        resolution=resolution,
                        explanation=explanation,
                        comparable=comparable,
                        score=score,
                    )
                )
    contradictions.sort(key=lambda item: (-item.score, item.topic_id))
    return contradictions[:limit]


def _score(resolution: str, a: Claim, b: Claim) -> float:
    """Приоритет для врача: сначала то, что требует решения, а не то, что объяснено."""
    base = {
        "substantive": 1.0,
        "normative_vs_data": 0.95,
        "unexplained": 0.7,
        "explained": 0.4,
        "different_outcome": 0.15,
    }.get(resolution, 0.3)
    # КР против литературы — самый интересный случай: норматив против данных.
    sources = {a.source.casefold(), b.source.casefold()}
    if "minzdrav" in sources:
        base += 0.25
    # Свежее расхождение важнее старого.
    years = []
    for claim in (a, b):
        match = re.search(r"(19|20)\d{2}", claim.published or "")
        if match:
            years.append(int(match.group(0)))
    if len(years) == 2 and abs(years[0] - years[1]) >= 3:
        base += 0.1
    return round(min(base, 1.5), 3)


# --------------------------------------------------------------------------
# Граф противоречий: та же схема, что у остальных графов приложения
# --------------------------------------------------------------------------
NODE_COLORS = {
    "topic": "#7B1FA2",
    "claim": "#00695C",
    "paper": "#E56B12",
}
LINK_COLORS = {
    "topic_claim": "#9575CD",
    "agrees": "#2E7D32",
    "contradicts": "#C62828",
    "cites": "#303F9F",
}


def build_contradiction_graph(
    records: Sequence[dict[str, Any]],
    *,
    contradictions: Sequence[Contradiction] | None = None,
    max_claims: int = 60,
) -> dict[str, Any]:
    """Граф: тема -> утверждения, рёбра «согласуется» / «противоречит».

    В отличие от карты связей, где 3D показывает структуру, здесь третья ось
    несёт смысл: положительные и отрицательные утверждения разнесены по разным
    сторонам темы, поэтому конфликт видно без нажатий.
    """
    found = list(contradictions) if contradictions is not None else find_contradictions(records, limit=max_claims)
    claims = detect_claims(records)[:max_claims]

    nodes: dict[str, dict[str, Any]] = {}
    links: dict[tuple[str, str, str], dict[str, Any]] = {}
    labels = {topic["id"]: topic["label"] for topic in TOPICS}

    def add_node(node_id: str, node_type: str, label: str, **extra: Any) -> None:
        if node_id in nodes:
            return
        nodes[node_id] = {
            "id": node_id,
            "type": node_type,
            "label": label,
            "color": NODE_COLORS.get(node_type, "#616161"),
            "value": extra.pop("value", 2.0),
            **extra,
        }

    def add_link(source: str, target: str, kind: str, basis: str) -> None:
        key = (source, target, kind)
        if key in links or source not in nodes or target not in nodes:
            return
        links[key] = {
            "source": source,
            "target": target,
            "type": kind,
            "color": LINK_COLORS.get(kind, "#757575"),
            "relation_basis": basis,
        }

    for claim in claims:
        topic_id = f"topic:{claim.topic_id}"
        add_node(topic_id, "topic", labels.get(claim.topic_id, claim.topic_id), value=5.0,
                 summary="Тема, по которой сопоставляются утверждения источников.")
        claim_id = f"claim:{claim.chunk_id}"
        add_node(
            claim_id,
            "claim",
            claim.title[:90],
            value=2.5,
            direction=claim.direction,
            summary=claim.quote,
            details=[
                {"label": "Направление", "value": _direction_ru(claim.direction)},
                {"label": "Источник", "value": claim.source},
                {"label": "Год", "value": claim.published},
                {"label": "Цитата", "value": claim.quote[:350]},
            ],
            query_terms=[claim.topic_id],
        )
        add_link(claim_id, topic_id, "topic_claim", "Утверждение относится к теме по терминам и исходу")

    for item in found:
        a = f"claim:{item.side_a.chunk_id}"
        b = f"claim:{item.side_b.chunk_id}"
        kind = "contradicts" if item.resolution in {"substantive", "normative_vs_data"} else "agrees"
        basis = item.explanation
        if a in nodes and b in nodes:
            add_link(a, b, kind, basis)

    return {
        "nodes": list(nodes.values()),
        "links": list(links.values()),
        "meta": {
            "kind": "contradictions",
            "topic_count": sum(1 for node in nodes.values() if node["type"] == "topic"),
            "claim_count": sum(1 for node in nodes.values() if node["type"] == "claim"),
            "contradiction_count": len(found),
            "substantive_count": sum(1 for item in found if item.resolution == "substantive"),
            "normative_count": sum(1 for item in found if item.resolution == "normative_vs_data"),
            "explained_count": sum(1 for item in found if item.resolution == "explained"),
            "node_count": len(nodes),
            "link_count": len(links),
            "note": "Рёбра «противоречит» и «согласуется» рассчитаны по лексическим правилам, а не моделью. "
                    "Пустой граф означает «в этих фрагментах расхождений не найдено», а не «источники согласны».",
        },
    }


def _direction_ru(direction: str) -> str:
    return {
        "positive": "эффект есть / польза",
        "negative": "эффекта нет / нет различий",
        "increased_risk": "риск повышен",
        "unknown": "направление не определено",
    }.get(direction, direction)


def summarize(contradictions: Sequence[Contradiction]) -> dict[str, Any]:
    """Короткая сводка для интерфейса и отчёта."""
    def count(*kinds: str) -> int:
        return sum(1 for item in contradictions if item.resolution in kinds)

    counts = {
        "substantive": count("substantive"),
        "normative_vs_data": count("normative_vs_data"),
        "unexplained": count("unexplained"),
        "explained": count("explained"),
        "different_outcome": count("different_outcome"),
    }
    return {
        "total": len(contradictions),
        **counts,
        "needs_decision": counts["substantive"] + counts["normative_vs_data"] + counts["unexplained"],
        "topics": sorted({item.topic_label for item in contradictions}),
        "headline": _headline(len(contradictions), counts),
    }


def _headline(total: int, counts: dict[str, int]) -> str:
    if total == 0:
        return "Расхождений в этих фрагментах не найдено. Это не означает, что источники согласны."
    if counts["normative_vs_data"]:
        return (
            f"Расхождений: {total}. Из них {counts['normative_vs_data']} — норматив против данных: "
            "клиническая рекомендация говорит одно, исследование сообщает другое. Это требует решения врача."
        )
    if counts["substantive"]:
        return (
            f"Расхождений: {total}, из них содержательных: {counts['substantive']}. "
            "Содержательное расхождение — сопоставимые исследования с противоположным выводом."
        )
    if counts["unexplained"]:
        return (
            f"Расхождений: {total}, из них {counts['unexplained']} без объясняющей разницы в дизайне. "
            "Считать неопределённостью, а не доказанным конфликтом."
        )
    return (
        f"Расхождений: {total}, все объяснимы разницей дизайна, популяции или исхода. "
        "Это не конфликт доказательств, но и не согласие."
    )


def contradictions_for_question(
    question: str,
    records: Sequence[dict[str, Any]],
    *,
    limit: int = 10,
) -> list[Contradiction]:
    """Оставить расхождения, релевантные вопросу (по темам вопроса)."""
    topics = {topic["id"] for topic in topic_of(question)}
    if not topics:
        return []
    return [item for item in find_contradictions(records, limit=limit * 3) if item.topic_id in topics][:limit]
