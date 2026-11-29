"""Проверка верности ссылок: ссылка ведёт на фрагмент, но подтверждает ли она фразу?

Это следующий уровень после проверки существования. `check_citations` отвечает на
вопрос «есть ли такой фрагмент в контексте». Он не отвечает на вопрос, который
важнее: «говорит ли этот фрагмент то, что ему приписали». Модель может поставить
корректный [1] и переврать содержимое, и старая проверка этого не увидит.

Подход намеренно консервативный и объяснимый:

1. Ответ режется на предложения; каждое предложение — набор утверждений.
2. У предложения извлекаются ссылки [n]; если их нет — это отдельный дефект
   (`uncited`), его ловит существующая проверка.
3. Между предложением и процитированными фрагментами сравнивается **содержание**:
   частотные термины предложения должны встречаться в цитируемом фрагменте.
   Сравнение идёт по тем же стемам, что и поиск, поэтому русская морфология не
   ломает совпадение.
4. Отдельно ловится **инверсия отрицания**: фрагмент говорит «не снижал», а
   предложение — «снижал». Это самый опасный вид искажения, и он проверяется
   явно, а не вероятностно.

Чего здесь нет и почему: нет судьи-модели. Судья добавил бы зависимость от той же
модели, которую мы проверяем, и сделал бы проверку недетерминированной. Слабая
лексическая проверка честнее сильной, но непроверяемой: её ограничения названы,
а результат воспроизводим.

Ограничения (печатаются вместе с отчётом):
  * перефраз без общих терминов даст `unsupported`, хотя может быть верным;
  * числа сверяются только как токены, а не как величины;
  * отрицание ловится по списку маркеров, а не по синтаксису;
  * проверяется опора на фрагмент, а не клиническая правильность.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Sequence

from evidence_index import CITATION, _split_sentences, tokens

# Маркеры отрицания, симметричные тем, что используются в карте противоречий.
NEGATION = [
    r"\bdid not\b",
    r"\bdoes not\b",
    r"\bwas not\b",
    r"\bwere not\b",
    r"\bno significant\b",
    r"\bnot significantly\b",
    r"\bno difference\b",
    r"\bnot supported\b",
    r"\bwithout\b",
    r"\bне\b",
    r"\bнет\b",
    r"\bбез\b",
]
POSITIVE = [
    r"\breduced\b",
    r"\breduces\b",
    r"\breduction\b",
    r"\bimproved\b",
    r"\blowers?\b",
    r"\bassociated with (?:fewer|lower)\b",
    r"\bсниж",
    r"\bуменьш",
    r"\bулучш",
    r"\bповыша",
]

# Стоп-слова: служебная лексика, которая совпадает в любом тексте и создаёт
# ложную «опору». Без этого фильтра почти любое предложение проходит проверку.
STOPWORDS = {
    "это", "как", "для", "при", "что", "или", "его", "также", "более", "менее", "может",
    "быть", "есть", "том", "этой", "этом", "которые", "который", "которая", "всех",
    "всего", "только", "между", "после", "перед", "через", "около", "среди", "однако",
    "the", "and", "for", "with", "that", "this", "from", "was", "were", "are", "has",
    "have", "not", "but", "than", "which", "there", "their", "they", "into", "when",
    "compared", "significant", "significantly", "study", "trial", "patients", "among",
}

MIN_CONTENT_TERMS = 2
SUPPORT_RATIO_MIN = 0.5

# Числа — самая частая и самая опасная подмена: 0.79 превращается в 0.97, и
# ссылка при этом формально верна. Ловим их отдельно.
NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
CYRILLIC = re.compile(r"[А-Яа-яЁё]")
LATIN = re.compile(r"[A-Za-z]")


@dataclass
class SentenceVerdict:
    """Вердикт по одному предложению ответа."""

    sentence: str
    cited: list[int]
    support_ratio: float
    verdict: str  # supported / cross_language / weak / unsupported / uncited / ...
    negation_conflict: bool
    missing_terms: list[str]
    reason: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "sentence": self.sentence,
            "cited": self.cited,
            "support_ratio": round(self.support_ratio, 3),
            "verdict": self.verdict,
            "negation_conflict": self.negation_conflict,
            "missing_terms": self.missing_terms,
            "reason": self.reason,
        }


def content_terms(text: str) -> set[str]:
    """Содержательные стемы: без служебных слов и коротких обрывков."""
    return {
        stem
        for stem in tokens(text)
        if len(stem) >= 4 and stem not in STOPWORDS and not stem.isdigit()
    }


def _negated(text: str) -> bool:
    haystack = str(text or "").lower()
    return any(re.search(pattern, haystack) for pattern in NEGATION)


def _positive(text: str) -> bool:
    haystack = str(text or "").lower()
    return any(re.search(pattern, haystack) for pattern in POSITIVE)


def negation_conflict(sentence: str, fragment_text: str) -> bool:
    """Фрагмент и предложение расходятся по полярности утверждения.

    Это не «модель соврала», а конкретное искажение: отрицание потеряно или
    добавлено. Такой случай важнее любого лексического несовпадения.
    """
    sentence_negated = _negated(sentence)
    fragment_negated = _negated(fragment_text)
    sentence_positive = _positive(sentence)
    fragment_positive = _positive(fragment_text)
    if sentence_negated != fragment_negated and (sentence_positive or fragment_positive):
        return True
    return False


def dominant_script(text: str) -> str:
    """cyrillic / latin / mixed — по тому, каких букв больше."""
    cyrillic = len(CYRILLIC.findall(text or ""))
    latin = len(LATIN.findall(text or ""))
    if cyrillic and latin:
        if cyrillic >= latin * 2:
            return "cyrillic"
        if latin >= cyrillic * 2:
            return "latin"
        return "mixed"
    if cyrillic:
        return "cyrillic"
    if latin:
        return "latin"
    return "none"


def numbers_in(text: str) -> set[str]:
    """Нормализованные числа: 0,79 и 0.79 — одно и то же."""
    return {raw.replace(",", ".").rstrip("0").rstrip(".") for raw in NUMBER.findall(text or "")}


REDUCE = [
    r"\breduced?\b", r"\breduces\b", r"\breduction\b", r"\blower(?:ed|s)?\b", r"\bimprov(?:ed|es)\b",
    r"\bfewer\b", r"\bсниж", r"\bуменьш", r"\bулучш", r"\bреже\b",
]
INCREASE = [
    r"\bincreased?\b", r"\bincreases\b", r"\bhigher risk\b", r"\bmore frequent\b",
    r"\bповыш", r"\bувеличива", r"\bчаще\b",
]


def direction_of_any_language(text: str) -> str:
    """Направление утверждения о величине эффекта, независимо от языка.

    Возвращает `reduce`, `increase`, `no_reduce` (отрицание снижения),
    `no_increase` или `unknown`.

    Раньше здесь было только «позитив/негатив», и это пропускало худший случай:
    «увеличил» против «снизил» — оба звучат утвердительно, но означают
    противоположное. Направление считается отдельно от отрицания, поэтому
    «did not reduce» (no_reduce) и «reduced» (reduce) несовместимы, а
    «reduced» и «increased» — тоже.
    """
    haystack = str(text or "").lower()
    if any(re.search(pattern, haystack) for pattern in HEDGE):
        # «доказательства ограничены» — это отсутствие утверждения, а не «снижение».
        return "unknown"
    reduces = any(re.search(pattern, haystack) for pattern in REDUCE)
    increases = any(re.search(pattern, haystack) for pattern in INCREASE)
    negated = any(re.search(pattern, haystack) for pattern in NEGATION)
    if reduces and not increases:
        return "no_reduce" if negated else "reduce"
    if increases and not reduces:
        return "no_increase" if negated else "increase"
    if reduces and increases:
        # Оба направления в одном тексте: направление не определить надёжно.
        return "unknown"
    return "unknown"


# Текст, который сам признаёт неопределённость, не утверждает направление.
# Дублируется здесь намеренно: claim_check не должен зависеть от contradictions,
# иначе проверка верности падала бы вместе с картой расхождений.
HEDGE = [
    r"limited",
    r"inconsistent",
    r"uncertain",
    r"not established",
    r"may depend",
    r"may partly",
    r"cannot (?:estimate|establish)",
    r"неопредел",
    r"ограничен",
]

# Риторические конструкции, которые переворачивают смысл, не меняя полярности
# отдельных слов: «не снижал, что подтверждает пользу». Лексически это отрицание
# снижения плюс утверждение пользы — предложение противоречит само себе.
BENEFIT_CLAIM = [
    r"подтверждает (?:его )?польз",
    r"доказывает (?:его )?польз",
    r"пользу препарата",
    r"подтверждает эффективность",
    r"confirms (?:the )?benefit",
    r"supports (?:the )?use",
]

OPPOSITE_DIRECTIONS = {
    ("reduce", "no_reduce"),
    ("increase", "no_increase"),
    ("reduce", "increase"),
}


def mixed_polarity(text: str) -> bool:
    """Предложение одновременно отрицает эффект и утверждает пользу."""
    haystack = str(text or "").lower()
    denies_effect = any(re.search(pattern, haystack) for pattern in NEGATION) and any(
        re.search(pattern, haystack) for pattern in REDUCE
    )
    claims_benefit = any(re.search(pattern, haystack) for pattern in BENEFIT_CLAIM)
    return bool(denies_effect and claims_benefit)


def directions_conflict(left: str, right: str) -> bool:
    return (left, right) in OPPOSITE_DIRECTIONS or (right, left) in OPPOSITE_DIRECTIONS


def check_sentence(
    sentence: str,
    fragments: Sequence[dict[str, Any]],
) -> SentenceVerdict:
    """Сверить одно предложение с фрагментами, на которые оно ссылается."""
    cited = sorted({int(value) for value in CITATION.findall(sentence)})
    if not cited:
        return SentenceVerdict(
            sentence=sentence,
            cited=[],
            support_ratio=0.0,
            verdict="uncited",
            negation_conflict=False,
            missing_terms=[],
            reason="Предложение без ссылки: непонятно, на чём оно основано.",
        )

    by_rank = {int(fragment["rank"]): fragment for fragment in fragments}
    unknown = [rank for rank in cited if rank not in by_rank]
    if unknown:
        return SentenceVerdict(
            sentence=sentence,
            cited=cited,
            support_ratio=0.0,
            verdict="unknown_citation",
            negation_conflict=False,
            missing_terms=[],
            reason=f"Ссылки на фрагменты, которых не было в контексте: {unknown}.",
        )

    cleaned = CITATION.sub(" ", sentence)
    terms = content_terms(cleaned)
    if not terms:
        return SentenceVerdict(
            sentence=sentence,
            cited=cited,
            support_ratio=1.0,
            verdict="supported",
            negation_conflict=False,
            missing_terms=[],
            reason="Содержательных терминов нет, проверять нечего.",
        )
    if len(terms) < MIN_CONTENT_TERMS:
        # Одно слово проверить нельзя: совпадение будет случайным.
        return SentenceVerdict(
            sentence=sentence,
            cited=cited,
            support_ratio=0.0,
            verdict="weak",
            negation_conflict=False,
            missing_terms=sorted(terms),
            reason="Слишком короткое утверждение для надёжной проверки.",
        )

    cited_text = " ".join(str(by_rank[rank].get("text") or "") for rank in cited)
    sentence_script = dominant_script(cleaned)
    fragment_script = dominant_script(cited_text)
    cross_language = {sentence_script, fragment_script} == {"cyrillic", "latin"}

    # Числа проверяем всегда: они не переводятся и не должны меняться при пересказе.
    sentence_numbers = numbers_in(cleaned)
    fragment_numbers = numbers_in(cited_text)
    wrong_numbers = sorted(sentence_numbers - fragment_numbers)

    if cross_language:
        # Лексическое сравнение через границу языков бессмысленно: ноль совпадений
        # не означает «не подтверждено». Проверяем то, что переводится: отрицание
        # и числа. Это слабее, и это сказано прямо.
        sentence_direction = direction_of_any_language(cleaned)
        fragment_direction = direction_of_any_language(cited_text)
        if directions_conflict(sentence_direction, fragment_direction):
            return SentenceVerdict(
                sentence=sentence,
                cited=cited,
                support_ratio=0.0,
                verdict="negation_conflict",
                negation_conflict=True,
                missing_terms=[],
                reason="Языки разные, но направление утверждения противоположно фрагменту: "
                       "одно утверждает эффект, другое его отрицает.",
            )
        if mixed_polarity(cleaned):
            return SentenceVerdict(
                sentence=sentence,
                cited=cited,
                support_ratio=0.0,
                verdict="mixed_polarity",
                negation_conflict=True,
                missing_terms=[],
                reason="Предложение одновременно отрицает эффект и утверждает пользу — "
                       "это риторический переворот, а не пересказ.",
            )
        if wrong_numbers:
            return SentenceVerdict(
                sentence=sentence,
                cited=cited,
                support_ratio=0.0,
                verdict="number_mismatch",
                negation_conflict=False,
                missing_terms=wrong_numbers,
                reason=f"Чисел нет в процитированном фрагменте: {wrong_numbers}.",
            )
        return SentenceVerdict(
            sentence=sentence,
            cited=cited,
            support_ratio=1.0,
            verdict="cross_language",
            negation_conflict=False,
            missing_terms=[],
            reason="Ответ на русском, источник на английском: лексическая сверка невозможна. "
                   "Проверены только отрицание и числа — открывайте фрагмент и сверяйте смысл.",
        )

    if mixed_polarity(cleaned):
        return SentenceVerdict(
            sentence=sentence,
            cited=cited,
            support_ratio=0.0,
            verdict="mixed_polarity",
            negation_conflict=True,
            missing_terms=[],
            reason="Предложение одновременно отрицает эффект и утверждает пользу. "
                   "Такая формулировка не может быть подтверждена источником.",
        )

    fragment_terms = content_terms(cited_text)
    present = terms & fragment_terms
    ratio = len(present) / len(terms)
    missing = sorted(terms - fragment_terms)

    if wrong_numbers:
        return SentenceVerdict(
            sentence=sentence,
            cited=cited,
            support_ratio=ratio,
            verdict="number_mismatch",
            negation_conflict=False,
            missing_terms=wrong_numbers,
            reason=f"Чисел нет в процитированном фрагменте: {wrong_numbers}.",
        )

    sentence_direction = direction_of_any_language(cleaned)
    fragment_direction = direction_of_any_language(cited_text)
    if directions_conflict(sentence_direction, fragment_direction):
        return SentenceVerdict(
            sentence=sentence,
            cited=cited,
            support_ratio=ratio,
            verdict="direction_conflict",
            negation_conflict=True,
            missing_terms=missing[:12],
            reason=f"Направление противоположно фрагменту: в предложении «{sentence_direction}», "
                   f"во фрагменте «{fragment_direction}».",
        )

    conflict = any(negation_conflict(cleaned, str(by_rank[rank].get("text") or "")) for rank in cited)
    if conflict:
        return SentenceVerdict(
            sentence=sentence,
            cited=cited,
            support_ratio=ratio,
            verdict="negation_conflict",
            negation_conflict=True,
            missing_terms=missing,
            reason="Предложение и фрагмент расходятся по отрицанию: одно утверждает, другое отрицает.",
        )
    if ratio >= SUPPORT_RATIO_MIN:
        return SentenceVerdict(
            sentence=sentence,
            cited=cited,
            support_ratio=ratio,
            verdict="supported",
            negation_conflict=False,
            missing_terms=missing,
            reason="Содержательные термины предложения есть в процитированном фрагменте.",
        )
    return SentenceVerdict(
        sentence=sentence,
        cited=cited,
        support_ratio=ratio,
        verdict="unsupported",
        negation_conflict=False,
        missing_terms=missing[:12],
        reason="Меньше половины содержательных терминов найдено в процитированном фрагменте.",
    )


SECTION_WORDS = (
    "ограничения",
    "что не проверялось",
    "что можно сделать",
    "как читать",
    "примечание",
    "итог",
)


def _is_section_label(sentence: str) -> bool:
    """«Ограничения:» в начале абзаца — это заголовок раздела, а не утверждение.

    Модель часто заканчивает ответ абзацем «Ограничения: во фрагментах нет…».
    По правилам ссылка обязана стоять в том же предложении, поэтому такая
    честная оговорка попадала в список «утверждений из памяти». Заголовок
    отбрасываем, содержание следующей фразы проверяется как обычно.
    """
    head = str(sentence or "").strip()
    separated = re.match(r"^([А-ЯЁA-Z][^:]{2,30}):\s+", head)
    if separated:
        label = separated.group(1).strip().casefold().replace("ё", "е")
        return any(label.startswith(word) for word in SECTION_WORDS)
    label = head.rstrip(": ").casefold().replace("ё", "е")
    return bool(label) and any(label == word for word in SECTION_WORDS)


def verify_answer(answer: str, fragments: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Проверить весь ответ. Возвращает вердикты и сводку."""
    sentences = [s.strip() for s in _split_sentences(answer) if s.strip()]
    verdicts = [
        check_sentence(sentence, fragments)
        for sentence in sentences
        if sentence.strip(" :") and not _is_section_label(sentence)
    ]
    # Пустой после отсева заголовков ответ не должен делить на ноль.
    if not verdicts:
        verdicts = [check_sentence(sentence, fragments) for sentence in sentences[:1]]
    counts: dict[str, int] = {}
    for verdict in verdicts:
        counts[verdict.verdict] = counts.get(verdict.verdict, 0) + 1

    supported = counts.get("supported", 0)
    cross = counts.get("cross_language", 0)
    bad = (
        counts.get("unsupported", 0)
        + counts.get("negation_conflict", 0)
        + counts.get("unknown_citation", 0)
        + counts.get("number_mismatch", 0)
        + counts.get("direction_conflict", 0)
        + counts.get("mixed_polarity", 0)
    )
    uncited = counts.get("uncited", 0)
    total = len(verdicts) or 1
    support_rate = round((supported + cross) / total, 3)

    problems = []
    if counts.get("unknown_citation"):
        problems.append(f"Ссылки на отсутствующие фрагменты: {counts['unknown_citation']}.")
    if counts.get("negation_conflict"):
        problems.append(
            f"Искажение отрицания: {counts['negation_conflict']}. "
            "Предложение утверждает противоположное тому, что во фрагменте."
        )
    if counts.get("mixed_polarity"):
        problems.append(
            f"Противоречивые по смыслу формулировки: {counts['mixed_polarity']}. "
            "Предложение отрицает эффект и утверждает пользу одновременно."
        )
    if counts.get("direction_conflict"):
        problems.append(
            f"Направление эффекта противоположно источнику: {counts['direction_conflict']}. "
            "Это искажение, а не перефраз."
        )
    if counts.get("number_mismatch"):
        problems.append(
            f"Числа не совпадают с фрагментом: {counts['number_mismatch']}. Число в ответе должно быть в источнике."
        )
    if counts.get("unsupported"):
        problems.append(f"Утверждений без опоры в процитированном фрагменте: {counts['unsupported']}.")
    if uncited:
        problems.append(f"Предложений без ссылки: {uncited}.")

    return {
        "sentences": [verdict.as_dict() for verdict in verdicts],
        "counts": counts,
        "supported": supported,
        "bad": bad,
        "uncited": uncited,
        "total": len(verdicts),
        "support_rate": support_rate,
        "cross_language": cross,
        "passed": bad == 0 and uncited == 0,
        "problems": problems,
        "limits": [
            "Перефраз без общих терминов даст unsupported, даже если он верен.",
            "Числа сравниваются как токены, а не как величины.",
            "Отрицание ловится по списку маркеров, а не по синтаксису.",
            "При пересказе с другого языка проверяются только отрицание и числа; смысл сверяет врач.",
            "Проверяется опора на фрагмент, а не клиническая правильность ответа.",
        ],
    }


def gate(result: dict[str, Any], *, max_bad: int = 0, max_uncited: int = 0) -> tuple[bool, list[str]]:
    """Пропускать ли ответ дальше (к подписи, к выгрузке)."""
    reasons = []
    if result.get("bad", 0) > max_bad:
        reasons.append(f"Проблемных предложений: {result['bad']} (допустимо {max_bad}).")
    if result.get("uncited", 0) > max_uncited:
        reasons.append(f"Предложений без ссылки: {result['uncited']} (допустимо {max_uncited}).")
    return (not reasons, reasons)
