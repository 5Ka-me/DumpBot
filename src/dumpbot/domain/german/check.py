"""Checking an answer against the expected ones (docs/features/german.md §2.3). Pure.

German: case and the punctuation around the answer do not matter; ``ae/oe/ue/ss`` for ``ä/ö/ü/ß`` and one typo (in
an answer of 4+ letters) are "almost" (counted right, the correct spelling shown); in a strict (spelling) exercise
they are wrong. The article of a noun is optional, a wrong one is wrong. Russian: any of the variants, ``ё`` = ``е``,
a part in parentheses is optional.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Final, Literal

Result = Literal["right", "almost", "wrong"]
RIGHT: Final = "right"
ALMOST: Final = "almost"
WRONG: Final = "wrong"

ARTICLES: Final = ("der", "die", "das")
_FOLD: Final = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})
_PLAIN: Final = str.maketrans({"ä": "a", "ö": "o", "ü": "u", "ß": "ss"})
_EDGE_PUNCT: Final = " \t\n.,!?;:«»\"'„“”()…-–—"
_QUOTES: Final = str.maketrans({"’": "'", "‘": "'", "`": "'", "´": "'"})
_PARENS_RE: Final = re.compile(r"\([^)]*\)")
_SPACES_RE: Final = re.compile(r"\s+")
_INNER_PUNCT_RE: Final = re.compile(r"[.,!?;:«»\"„“”()…–—]")


@dataclass(frozen=True)
class Verdict:
    result: Result
    expected: str  # the best expected answer (shown with the verdict)
    note: str | None = None  # why "almost" / what was wrong, in Russian

    @property
    def ok(self) -> bool:
        return self.result != WRONG


def clean(text: str) -> str:
    """Trimmed, one space between words, typographic quotes unified, outer punctuation off."""
    text = _SPACES_RE.sub(" ", text.translate(_QUOTES)).strip()
    return text.strip(_EDGE_PUNCT)


def fold(text: str) -> str:
    """Lower case with umlauts and ß spelled out: the form "almost" answers are compared in."""
    return clean(text).lower().translate(_FOLD)


def same_but_umlauts(a: str, b: str) -> bool:
    """Equal when umlauts are spelled out ("ue") or dropped ("u")."""
    a, b = clean(a).lower(), clean(b).lower()
    return a.translate(_FOLD) == b.translate(_FOLD) or a.translate(_PLAIN) == b.translate(_PLAIN)


def distance(a: str, b: str, limit: int = 2) -> int:
    """Levenshtein distance (with transpositions), cut at ``limit`` + 1."""
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    prev2: list[int] | None = None
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i] + [0] * len(b)
        for j, cb in enumerate(b, 1):
            cost = 0 if ca == cb else 1
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
            if prev2 is not None and i > 1 and j > 1 and ca == b[j - 2] and a[i - 2] == cb:
                cur[j] = min(cur[j], prev2[j - 2] + 1)
        prev2, prev = prev, cur
        if min(cur) > limit:
            return limit + 1
    return prev[-1]


def _split_article(text: str) -> tuple[str | None, str]:
    parts = text.split(" ", 1)
    if len(parts) == 2 and parts[0].lower() in ARTICLES:
        return parts[0].lower(), parts[1]
    return None, text


def check_de(answer: str, expected: Sequence[str], *, article: str | None = None, strict: bool = False) -> Verdict:
    """A German word / form / short phrase. ``expected``: the accepted spellings (the first is shown); ``article``: the
    noun's article (an answer may give it, a wrong one is wrong)."""
    shown = f"{article} {expected[0]}" if article else expected[0]
    # Only a noun's answer may start with its article ("Das macht nichts" is a phrase, not "das" + "macht nichts").
    given_article, given = _split_article(clean(answer)) if article else (None, clean(answer))
    if not given:
        return Verdict(WRONG, shown, "Пустой ответ")
    if article and given_article and given_article != article:
        return Verdict(WRONG, shown, f"Артикль: {article}, а не {given_article}")
    targets = [clean(e) for e in expected]
    for target in targets:
        if given == target:
            return Verdict(RIGHT, shown)
    for target in targets:
        if given.lower() == target.lower():
            if target[:1].isupper() and not given[:1].isupper() and article:
                return Verdict(RIGHT, shown, "Существительные пишутся с большой буквы")
            return Verdict(RIGHT, shown)
    folded = fold(given)
    for target in targets:
        if same_but_umlauts(given, target):
            if strict:
                return Verdict(WRONG, shown, "Буквы ä, ö, ü, ß здесь обязательны")
            return Verdict(ALMOST, shown, "Пиши с умляутами: ä, ö, ü, ß")
    for target in targets:
        if len(target) >= 4 and distance(folded, fold(target), 1) <= 1:
            if strict:
                return Verdict(WRONG, shown, "Ошибка в написании")
            return Verdict(ALMOST, shown, "Почти: одна буква не та")
    return Verdict(WRONG, shown)


def without_article(text: str) -> str:
    """The answer without a leading der / die / das."""
    return _split_article(clean(text))[1]


def is_form_of(answer: str, forms: Iterable[str]) -> bool:
    """The answer is one of ``forms`` exactly (case and spelled-out umlauts aside): "Apfel" is the singular, not
    "Äpfel" without the dots."""
    given = without_article(answer)
    return bool(given) and any(fold(given) == fold(f) for f in forms)


def ru_keys(ru: str) -> set[str]:
    """The Russian variants of a translation, folded (lower case, ``ё`` = ``е``): two words sharing one cannot be
    told apart by it."""
    return {_fold_ru(v) for v in ru_variants(ru)}


def ru_variants(ru: str) -> list[str]:
    """The accepted Russian answers of a translation "собака; пёс" / "жить (проживать)"."""
    out: list[str] = []
    for variant in ru.split(";"):
        variant = variant.strip()
        if not variant:
            continue
        for form in (variant, _PARENS_RE.sub("", variant)):
            form = _SPACES_RE.sub(" ", form).strip()
            if form and form not in out:
                out.append(form)
    return out


def _fold_ru(text: str) -> str:
    return clean(text).lower().replace("ё", "е")


def check_ru(answer: str, ru: str) -> Verdict:
    """A Russian translation of a word: any variant of ``ru``; one typo in 5+ letters is "almost"."""
    variants = ru_variants(ru)
    shown = ru.split(";")[0].strip()
    given = _fold_ru(answer)
    if not given:
        return Verdict(WRONG, shown, "Пустой ответ")
    folded = [_fold_ru(v) for v in variants]
    if given in folded:
        return Verdict(RIGHT, shown)
    for target in folded:
        if len(target) >= 5 and distance(given, target, 1) <= 1:
            return Verdict(ALMOST, shown, "Почти: одна буква не та")
    return Verdict(WRONG, shown)


def _sentence_key(text: str) -> str:
    return _SPACES_RE.sub(" ", _INNER_PUNCT_RE.sub(" ", clean(text).translate(_QUOTES))).strip()


def check_sentence(answer: str, expected: Iterable[str]) -> Verdict | None:
    """A sentence against sample answers: punctuation and case do not matter, umlauts spelled out are "almost".
    None when it matches none of them (the AI decides)."""
    samples = [e for e in expected if e and e.strip()]
    if not samples:
        return None
    given = _sentence_key(answer)
    for sample in samples:
        if given.lower() == _sentence_key(sample).lower():
            return Verdict(RIGHT, sample)
    for sample in samples:
        if same_but_umlauts(given, _sentence_key(sample)):
            return Verdict(ALMOST, sample, "Пиши с умляутами: ä, ö, ü, ß")
    return None


def check_ru_sentence(answer: str, expected: Iterable[str]) -> Verdict | None:
    """A Russian sentence against sample translations (ё = е); None when none matches."""
    samples = [e for e in expected if e and e.strip()]
    given = _sentence_key(answer).lower().replace("ё", "е")
    for sample in samples:
        if given == _sentence_key(sample).lower().replace("ё", "е"):
            return Verdict(RIGHT, sample)
    return None
