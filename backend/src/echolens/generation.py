"""The answer generation capability: a question and retrieved passages in, a grounded answer
streamed as it is written, in the question's language, with the cited passages translated."""

import re
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Protocol

from echolens.providers import ProviderUnavailable, ServedBy

NO_ANSWER = "NO_ANSWER"
"""What a generator's reply starts with when the passages don't answer the question; a
sentence saying so, in the question's language, may follow it."""

TRANSLATIONS = "---TRANSLATIONS---"
"""The line that ends the answer and starts the translations of the cited passages."""

REPLY_FORMAT = f"""\
Reply in plain text: the answer, in the language of the question, with [n] markers. If the \
passages don't contain the answer, reply with {NO_ANSWER} followed, on the same line, by one \
short sentence in the language of the question saying that you found no answer to the \
question in the recordings, e.g. "{NO_ANSWER} Sorunuza kayıtlarda bir yanıt bulamadım." for \
a question in Turkish; write nothing else.

After the answer, if any passage you cited is in another language than the question, add a \
line with exactly {TRANSLATIONS}, then, for each such passage, a line starting with its \
marker followed by the passage's full text translated into the language of the question, \
e.g. "[2] <translation>". Write only the translation: don't repeat the original text, and add \
no label, quotes or notes. Translate nothing that is already in the question's language; \
leave out the {TRANSLATIONS} line when there is nothing to translate."""
"""The reply format every generator's prompt asks for; `AnswerReader` reads it."""


@dataclass(frozen=True)
class CitableChunk:
    """A retrieved chunk as the generator sees it. `number` is its Citation marker: [number].

    Transcripts don't say who is speaking; `hosts` and `guests` are who the Source's metadata
    says appears in it (empty when unknown), so "who said that?" can be answered. `language`
    is the transcript's language code (e.g. "en"), when known."""

    number: int
    source_title: str
    start_seconds: float
    end_seconds: float
    text: str
    hosts: tuple[str, ...] = ()
    guests: tuple[str, ...] = ()
    language: str | None = None


@dataclass(frozen=True)
class GeneratedAnswer:
    """`found` is False when the passages don't answer the question; then `cited` is empty,
    and `text` is the generator's sentence saying so, in the question's language (empty when
    it gave none).
    `cited` lists the passage numbers in the order the answer first cites them.
    `translations` holds, by passage number, the cited passages translated into the
    question's language: none for a passage already in that language, nor for one the
    generator left untranslated."""

    found: bool
    text: str
    cited: list[int]
    translations: dict[int, str] = field(default_factory=dict)


def _not_found(message: str = "") -> GeneratedAnswer:
    return GeneratedAnswer(found=False, text=message, cited=[])


class GenerationError(Exception):
    """Generation failed for a reason worth showing to the user."""


class GenerationUnavailable(GenerationError, ProviderUnavailable):
    """The provider's rate limit or quota was hit, or it isn't set up; the next provider in
    the chain is tried."""


class AnswerCutOff(GenerationError):
    """The reply stopped at the generator's length limit, before it was complete."""


class AnswerGenerator(Protocol):
    """Answers only from the given passages, citing them with [number] markers, in the
    `REPLY_FORMAT`. Yields the reply's text as it is generated. Raises
    GenerationUnavailable, before yielding anything, when it can't serve right now."""

    @property
    def served_by(self) -> ServedBy: ...

    def stream(self, question: str, passages: list[CitableChunk]) -> AsyncIterator[str]: ...


_MARKER = re.compile(r"\[(\d+)\]")
_PARTIAL_MARKER = re.compile(r"\[\d*$")
# Models decorate the TRANSLATIONS line: "--- Translations ---", "**---TRANSLATIONS---**".
_SEPARATOR = re.compile(r"[*_ \t]*-{2,}[ \t]*translations[ \t]*-{2,}[*_ \t]*", re.IGNORECASE)
_PARTIAL_SEPARATOR = re.compile(r"[*_ \t]*-+[ \t]*([a-z]*)[ \t]*-*[*_ \t]*$", re.IGNORECASE)
_TRANSLATION_ENTRY = re.compile(r"^[ \t]*\[(\d+)\]:?[ \t]*", re.MULTILINE)


class AnswerReader:
    """Reads a generator's reply as it streams in: `feed` each piece of it and show what it
    returns; `finish` gives the answer.

    What `feed` returns is safe to show at once: it never starts the reply when that might
    still be NO_ANSWER (in any case, with closing punctuation, or followed by the sentence
    saying no answer was found, which `finish` returns), it drops [n] markers that
    point at no passage, holding back a marker until it is complete, and it never shows the
    translations that follow the answer. An answer that cites no passage counts as not
    found: an uncited claim isn't grounded. Whether it cites one is known only at the end,
    so such an answer may be shown before `finish` withdraws it."""

    def __init__(self, passages: list[CitableChunk]) -> None:
        self._valid = {p.number for p in passages}
        self._originals = {p.number: p.text for p in passages}
        self._pending = ""  # received but not yet shown
        self._no_answer = False  # the reply started with NO_ANSWER
        self._shown: list[str] = []
        self._translations: str | None = None  # the reply after TRANSLATIONS, once it starts

    @property
    def answer_complete(self) -> bool:
        """Whether the answer has ended and only its translations are still to come."""
        return self._translations is not None

    def feed(self, piece: str) -> str:
        if self._translations is not None:
            self._translations += piece
            return ""
        self._pending += piece
        if self._no_answer:
            return ""
        if not self._shown:
            self._pending = self._pending.lstrip()
            if self._pending.upper().startswith(NO_ANSWER):
                self._no_answer = True  # the rest says so in the question's language
                return ""
            if NO_ANSWER.startswith(_as_no_answer(self._pending)):
                return ""  # may still be NO_ANSWER: show nothing yet
        if separator := _SEPARATOR.search(self._pending):
            self._translations = self._pending[separator.end() :]
            self._pending = self._pending[: separator.start()]
        cut = min(_partial_marker_start(self._pending), _partial_separator_start(self._pending))
        ready, self._pending = self._pending[:cut], self._pending[cut:]
        return self._show(ready)

    def finish(self, *, cut_off: bool = False) -> GeneratedAnswer:
        """The answer. After an `AnswerCutOff` while translating, pass `cut_off`: the last
        translation may be incomplete and is left out."""
        if self._no_answer or (not self._shown and _as_no_answer(self._pending) == NO_ANSWER):
            return _not_found(_no_answer_message(self._pending))
        self._show(self._pending)
        self._pending = ""
        text = "".join(self._shown).strip()
        cited = list(dict.fromkeys(int(n) for n in _MARKER.findall(text)))
        if not text or not cited:
            return _not_found()
        translations = {
            n: cleaned
            for n, t in _read_translations(self._translations or "", set(cited)).items()
            if (cleaned := _clean_translation(t, self._originals[n]))
        }
        if cut_off and translations:
            translations.popitem()
        return GeneratedAnswer(found=True, text=text, cited=cited, translations=translations)

    def _show(self, text: str) -> str:
        text = _MARKER.sub(lambda m: m.group(0) if int(m.group(1)) in self._valid else "", text)
        if text:
            self._shown.append(text)
        return text


def _partial_marker_start(text: str) -> int:
    """Where an unfinished [n] marker at the end of `text` starts; its length when none."""
    partial = _PARTIAL_MARKER.search(text)
    return partial.start() if partial else len(text)


def _partial_separator_start(text: str) -> int:
    """Where an unfinished TRANSLATIONS line at the end of `text` may start; its length when
    none."""
    partial = _PARTIAL_SEPARATOR.search(text)
    if partial and "TRANSLATIONS".startswith(partial.group(1).upper()):
        return partial.start()
    return len(text)


def _read_translations(section: str, cited: set[int]) -> dict[int, str]:
    """The "[n] <translation>" entries after TRANSLATIONS, in order, for the cited passages.
    A translation may span lines; only a cited passage's marker starts a new entry."""
    entries = [m for m in _TRANSLATION_ENTRY.finditer(section) if int(m.group(1)) in cited]
    ends = [m.start() for m in entries[1:]] + [len(section)] if entries else []
    translations = {
        int(m.group(1)): section[m.end() : end].strip()
        for m, end in zip(entries, ends, strict=True)
    }
    return {n: t for n, t in translations.items() if t}


def _as_no_answer(reply: str) -> str:
    """The reply as NO_ANSWER would read: models vary its case and may end it with a full stop."""
    return reply.strip().rstrip(".!").upper()


def _no_answer_message(reply: str) -> str:
    """The sentence after NO_ANSWER saying no answer was found; empty when there is none."""
    message = reply.strip()[len(NO_ANSWER) :]
    message = _SEPARATOR.split(message, maxsplit=1)[0]  # never a translation section
    # Not the colon, dash or quotes around it, but the sentence's own full stop.
    message = re.sub(r"[^\w.!?)]+$", "", re.sub(r"^\W+", "", message))
    return message if any(c.isalpha() for c in message) else ""


# A translation that also gives the original ends with the translation in brackets, often
# labelled: "Hey everybody... (Türkçe çeviri: "Herkese merhaba...")".
_BRACKETED_END = re.compile(r"\(([^()]+)\)\s*$", re.DOTALL)
_LABEL = re.compile(r"^[^\s:\"“]+(?:\s+[^\s:\"“]+){0,2}\s*:\s*")
_QUOTES = " \t\n\"'“”«»"


def _clean_translation(translation: str, original: str) -> str:
    """Only the translated text of a passage: models sometimes repeat the original first,
    then give the translation in brackets with a label."""
    text = translation.strip()
    if _normalized(text).startswith(_normalized(original)[:40]) and original.strip():
        bracketed = _BRACKETED_END.search(text)
        if bracketed:
            text = _LABEL.sub("", bracketed.group(1).strip(_QUOTES), count=1)
        else:
            # The original, then the translation in a paragraph of its own.
            paragraphs = [p for p in re.split(r"\n\s*\n", text) if p.strip()]
            text = paragraphs[-1] if len(paragraphs) > 1 else ""
    elif text.startswith("(") and text.endswith(")"):
        text = _LABEL.sub("", text[1:-1].strip(_QUOTES), count=1)
    return text.strip(_QUOTES)


def _normalized(text: str) -> str:
    return " ".join(text.lower().split())
