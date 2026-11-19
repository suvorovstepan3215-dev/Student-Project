"""Small local extractive summaries for PubMed abstracts using Sumy LSA.

The summarizer selects sentences from the abstract; it does not generate new
medical claims and does not send article text to an LLM or another service.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from sumy.nlp.stemmers import Stemmer
from sumy.nlp.tokenizers import Tokenizer
from sumy.parsers.plaintext import PlaintextParser
from sumy.summarizers.lsa import LsaSummarizer
from sumy.utils import get_stop_words

MAX_ABSTRACT_CHARACTERS = 12_000
_CYRILLIC_RE = re.compile(r"[\u0400-\u04FF]")
_WORD_RE = re.compile(r"[^\W\d_]+(?:[-'][^\W\d_]+)*", flags=re.UNICODE)


@dataclass(frozen=True)
class AbstractSummary:
    text: str
    method: str


def _split_sentences(text: str) -> list[str]:
    return [part.strip() for part in re.split(r"(?<=[.!?])\s+|\n+", text.strip()) if part.strip()]


class _RegexTokenizer:
    """Offline fallback when Sumy's NLTK sentence data is not installed."""

    def to_sentences(self, text: str) -> list[str]:
        return _split_sentences(text)

    def to_words(self, text: str) -> list[str]:
        return _WORD_RE.findall(text)


def summarize_abstract(text: str, max_sentences: int = 2) -> AbstractSummary:
    """Return up to ``max_sentences`` verbatim sentences from an abstract."""
    if not isinstance(text, str):
        raise ValueError("Аннотация должна быть текстом.")
    if isinstance(max_sentences, bool) or not isinstance(max_sentences, int) or not 1 <= max_sentences <= 3:
        raise ValueError("Для краткого описания разрешено от одного до трёх предложений.")

    text = text.strip()[:MAX_ABSTRACT_CHARACTERS]
    if not text:
        return AbstractSummary("", "empty")
    sentences = _split_sentences(text)
    if len(sentences) <= max_sentences:
        return AbstractSummary(" ".join(sentences), "abstract_excerpt")

    language = "russian" if _CYRILLIC_RE.search(text) else "english"
    try:
        try:
            tokenizer = Tokenizer(language)
            # Sumy checks for NLTK tokenizer data lazily, on first use.
            tokenizer.to_sentences(text)
        except LookupError:
            tokenizer = _RegexTokenizer()
            method = "sumy_lsa_regex"
        else:
            method = "sumy_lsa"

        parser = PlaintextParser.from_string(text, tokenizer)
        summarizer = LsaSummarizer(Stemmer(language))
        try:
            summarizer.stop_words = get_stop_words(language)
        except LookupError:
            pass
        selected = " ".join(str(sentence) for sentence in summarizer(parser.document, max_sentences)).strip()
        if selected:
            return AbstractSummary(selected, method)
    except Exception:
        # The input remains useful even if the local ranking model cannot run.
        pass

    return AbstractSummary(" ".join(sentences[:max_sentences]), "first_sentences")
