"""Exercise types, building an exercise from a word, the Leitner schedule and the level rule
(docs/features/german.md §2.2). Pure: randomness comes from the ``random.Random`` passed in.

An exercise is a JSON dict (``de_exercises.data``):
- ``prompt``  — the instruction ("Что значит"), ``show`` — what it is about ("der Hund"), ``hint`` — an optional line;
- ``options`` + ``correct`` — buttons and the index of the right one (button types), else none;
- ``expected`` — accepted answers; ``lang`` — the answer's language (de / ru); ``article`` — a noun's article (an
  answer may give it); ``strict`` — spelling counts (``spell``); ``ai`` — no local match goes to the AI check;
- ``explain`` — shown with the verdict.
"""

from __future__ import annotations

import random
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any, Final, Protocol

from dumpbot.domain.german.bank import ARTICLES, PERSONS
from dumpbot.domain.german.check import (
    RIGHT,
    WRONG,
    Verdict,
    check_de,
    check_ru,
    check_ru_sentence,
    check_sentence,
    clean,
    fold,
    is_form_of,
    ru_keys,
    ru_variants,
)

# Type -> level.
TYPES: Final[dict[str, int]] = {
    "pick_ru": 1,
    "pick_de": 1,
    "article": 2,
    "type_de": 2,
    "type_ru": 2,
    "plural": 3,
    "conj": 3,
    "spell": 3,
    "sentence": 4,
    "order": 4,
    "grammar": 5,
}
MAX_LEVEL: Final = 5
WORD_LEVEL_MAX: Final = 3  # vocabulary levels: from user level 3 on, every word
AI_TYPES: Final[frozenset[str]] = frozenset({"sentence", "order", "grammar"})  # made by the AI
BUTTON_TYPES: Final[frozenset[str]] = frozenset({"pick_ru", "pick_de", "article"})
CURRENT_SHARE: Final = 0.7  # of exercises of the current level; the rest repeat lower levels
OPTIONS: Final = 4

# Leitner: box -> wait after a right answer; a wrong answer puts the word back in box 1.
INTERVALS: Final[dict[int, timedelta]] = {
    1: timedelta(days=1),
    2: timedelta(days=3),
    3: timedelta(days=7),
    4: timedelta(days=14),
    5: timedelta(days=30),
}
LEARNED_BOX: Final = 4  # "выучено"
WRONG_WAIT: Final = timedelta(hours=4)

LEVEL_WINDOW: Final = 20  # the last answers of the current level that decide a level up
LEVEL_SHARE: Final = 0.95

LEVEL_NAMES: Final[dict[int, str]] = {
    1: "слова: выбор перевода",
    2: "слова: артикли и перевод вводом",
    3: "множественное число, спряжение, правописание",
    4: "предложения: перевод и порядок слов",
    5: "грамматика: падежи, Perfekt, модальные глаголы",
}


class WordLike(Protocol):
    id: int
    de: str
    ru: str
    pos: str
    article: str | None
    plural: str | None
    forms: Sequence[str] | None


def pick_type(level: int, rnd: random.Random) -> str:
    """A type: ``CURRENT_SHARE`` of the time one of ``level``, else one of a lower level."""
    level = max(1, min(level, MAX_LEVEL))
    target = level
    if level > 1 and rnd.random() >= CURRENT_SHARE:
        target = rnd.randint(1, level - 1)
    return rnd.choice([t for t, lv in TYPES.items() if lv == target])


def fits(kind: str, word: WordLike) -> bool:
    """Can ``word`` make an exercise of type ``kind``."""
    if kind in ("article",):
        return word.pos == "noun" and word.article in ARTICLES
    if kind == "plural":
        return word.pos == "noun" and bool(word.plural)
    if kind == "conj":
        return word.pos == "verb" and bool(word.forms) and len(word.forms or ()) == len(PERSONS)
    if kind == "spell":
        return word.pos in ("noun", "verb", "adj", "adv")
    return kind in TYPES and kind not in AI_TYPES


def word_types() -> list[str]:
    return [t for t in TYPES if t not in AI_TYPES]


def fallback_type(level: int, rnd: random.Random) -> str:
    """A word type for a level whose own types need the AI (the AI is not there): the level 3 types."""
    return rnd.choice([t for t, lv in TYPES.items() if lv == min(level, 3) and t not in AI_TYPES])


def display(word: WordLike) -> str:
    """The German word as shown: a noun with its article."""
    return f"{word.article} {word.de}" if word.pos == "noun" and word.article else word.de


def first_ru(word: WordLike) -> str:
    return word.ru.split(";")[0].strip()


def all_ru(word: WordLike) -> str:
    """Every meaning: "лавка, магазин"."""
    return ", ".join(v.strip() for v in word.ru.split(";") if v.strip())


def _explain(word: WordLike) -> str:
    text = f"{display(word)} — {word.ru.replace(';', ',')}"
    if word.pos == "noun" and word.plural:
        text += f" (мн. die {word.plural})"
    return text


def _options(right: str, others: list[str], rnd: random.Random) -> tuple[list[str], int]:
    seen = {right.lower()}
    picked: list[str] = []
    for other in others:
        if other.lower() not in seen:
            seen.add(other.lower())
            picked.append(other)
        if len(picked) == OPTIONS - 1:
            break
    options = [right, *picked]
    rnd.shuffle(options)
    return options, options.index(right)


def _pronoun(person: int) -> str:
    """ "ich", "du", "er", "wir", "ihr", "sie (они)": the plural "sie" is not the "sie" of "er/sie/es"."""
    return "sie (они)" if person == len(PERSONS) - 1 else PERSONS[person].split("/")[0]


def _other_forms(forms: Sequence[str], right: str) -> list[str]:
    """Forms of the word that are not the right answer (a form spelled like it — "das Zimmer, die Zimmer" — is)."""
    return list(dict.fromkeys(f for f in forms if f and fold(f) != fold(right)))


def build_word(kind: str, word: WordLike, pool: Sequence[WordLike], rnd: random.Random) -> dict[str, Any]:
    """The exercise of type ``kind`` about ``word``; ``pool``: other words for the wrong options (same part of speech
    preferred)."""
    same = [w for w in pool if w.id != word.id and w.pos == word.pos]
    rest = [w for w in pool if w.id != word.id and w.pos != word.pos]
    rnd.shuffle(same)
    rnd.shuffle(rest)
    own = ru_keys(word.ru)
    # A word sharing a meaning with the right one would be a second right option.
    distractors = [w for w in same + rest if not own & ru_keys(w.ru)]
    base: dict[str, Any] = {"explain": _explain(word), "word": display(word)}
    if kind == "pick_ru":
        options, correct = _options(first_ru(word), [first_ru(w) for w in distractors], rnd)
        return {
            **base,
            "prompt": "Что значит",
            "show": display(word),
            "options": options,
            "correct": correct,
            "lang": "ru",
        }
    if kind == "pick_de":
        options, correct = _options(display(word), [display(w) for w in distractors], rnd)
        return {
            **base,
            "prompt": "Как по-немецки",
            "show": first_ru(word),
            "options": options,
            "correct": correct,
            "lang": "de",
        }
    if kind == "article":
        return {
            **base,
            "prompt": "Какой артикль?",
            "show": f"{word.de} ({first_ru(word)})",
            "options": list(ARTICLES),
            "correct": ARTICLES.index(word.article or "der"),
            "lang": "art",
        }
    if kind in ("type_de", "spell"):
        out = {
            **base,
            "prompt": "Напиши без ошибок по-немецки" if kind == "spell" else "Напиши по-немецки",
            "show": f"«{all_ru(word)}»",
            "expected": [word.de],
            "lang": "de",
            "article": word.article if word.pos == "noun" else None,
            "strict": kind == "spell",
        }
        if word.pos == "noun":
            out["hint"] = "с артиклем: der / die / das" if kind == "spell" else "можно с артиклем"
            if kind == "spell":
                out["article_required"] = True
        return out
    if kind == "type_ru":
        return {
            **base,
            "prompt": "Переведи на русский",
            "show": display(word),
            "expected": ru_variants(word.ru),
            "lang": "ru",
            "ai": True,
        }
    if kind == "plural":
        return {
            **base,
            "prompt": "Множественное число",
            "show": f"{display(word)} ({first_ru(word)})",
            "expected": [word.plural or ""],
            "lang": "de",
            "article": "die",
            "hint": "die …",
            "wrong_forms": _other_forms([word.de], word.plural or ""),
        }
    if kind == "conj":
        forms = list(word.forms or ())
        person = rnd.randrange(len(PERSONS))
        pronouns = [_pronoun(i) for i in range(len(PERSONS))]
        return {
            **base,
            "prompt": "Поставь глагол в нужную форму",
            "show": f"{pronouns[person]} ___ ({word.de})",
            "hint": first_ru(word),
            "expected": [forms[person]],
            "lang": "de",
            "wrong_forms": _other_forms(forms, forms[person]),
            "explain": f"{pronouns[person]} {forms[person]} — {word.de}: "
            + ", ".join(f"{p} {f}" for p, f in zip(pronouns, forms, strict=True)),
        }
    raise ValueError(f"not a word exercise type: {kind}")


def build_sentence(kind: str, de: str, ru: str, rnd: random.Random) -> dict[str, Any]:
    """``sentence`` (a translation, either way) or ``order`` (the words shuffled) from a generated pair."""
    de, ru = de.strip(), ru.strip()
    if kind == "order":
        words = de.rstrip(".!?").split()
        shuffled = words[:]
        for _ in range(5):
            rnd.shuffle(shuffled)
            if shuffled != words:
                break
        return {
            "prompt": "Собери предложение",
            "show": " / ".join(shuffled),
            "hint": ru,
            "expected": [de],
            "lang": "de",
            "ai": True,
            "explain": f"{de} — {ru}",
            "source": {"de": de, "ru": ru},
        }
    if rnd.random() < 0.5:
        return {
            "prompt": "Переведи на немецкий",
            "show": ru,
            "expected": [de],
            "lang": "de",
            "ai": True,
            "explain": f"{ru} — {de}",
            "source": {"de": de, "ru": ru},
        }
    return {
        "prompt": "Переведи на русский",
        "show": de,
        "expected": [ru],
        "lang": "ru",
        "ai": True,
        "explain": f"{de} — {ru}",
        "source": {"de": de, "ru": ru},
    }


def build_grammar(question: str, hint: str, answers: Sequence[str], explanation: str) -> dict[str, Any]:
    full = [a.strip() for a in answers if a and a.strip()]
    return {
        "prompt": hint.strip() or "Заполни пропуск",
        "show": question.strip(),
        "expected": full,
        "lang": "de",
        "ai": True,
        "explain": explanation.strip() or (full[0] if full else ""),
        "gap": True,
    }


def option_verdict(data: dict[str, Any], index: int) -> Verdict:
    """A button pressed."""
    options = data.get("options") or []
    correct = int(data.get("correct", -1))
    shown = options[correct] if 0 <= correct < len(options) else ""
    return Verdict(RIGHT if index == correct else WRONG, shown)


def judge(data: dict[str, Any], answer: str) -> tuple[Verdict, bool]:
    """The local verdict on a typed answer, and whether the AI should decide instead (no local match for an answer
    that may be right in other words: the local verdict is then the fallback when the AI is not there)."""
    options = data.get("options")
    if options:  # a button exercise answered by text
        right = str(options[int(data.get("correct", 0))])
        if data.get("lang") == "ru":
            return check_ru(answer, right), False
        if data.get("lang") == "art":
            given = clean(answer).split(" ", 1)[0].lower()
            return Verdict(RIGHT if given == right else WRONG, right), False
        head, _, rest = right.partition(" ")
        if head in ARTICLES and rest:
            return check_de(answer, [rest], article=head), False
        return check_de(answer, [right]), False
    expected = [str(e) for e in data.get("expected") or []]
    lang = data.get("lang", "de")
    ai = bool(data.get("ai"))
    if lang == "ru":
        if data.get("source"):  # a sentence
            found = check_ru_sentence(answer, expected)
            return (found, False) if found else (Verdict(WRONG, expected[0] if expected else ""), ai)
        verdict = check_ru(answer, "; ".join(expected))
        return verdict, ai and verdict.result == WRONG
    if data.get("source") or data.get("gap"):
        found = check_sentence(answer, expected)
        if found is None and data.get("gap"):
            for sample in expected:  # only the missing word(s) given — exactly (a near miss is a wrong ending)
                if len(sample.split()) <= 3:
                    v = check_de(answer, [sample], strict=True)
                    if v.result == RIGHT:
                        return v, False
        return (found, False) if found else (Verdict(WRONG, expected[0] if expected else ""), ai)
    article = data.get("article")
    wrong_forms = data.get("wrong_forms") or []
    if wrong_forms and is_form_of(answer, wrong_forms) and not is_form_of(answer, expected):
        shown = f"{article} {expected[0]}" if article and expected else (expected[0] if expected else "")
        return Verdict(WRONG, shown, "Это другая форма слова"), False
    verdict = check_de(answer, expected or [""], article=article, strict=bool(data.get("strict")))
    if verdict.ok and data.get("article_required") and article:
        given = clean(answer).split(" ", 1)[0].lower()
        if given not in ARTICLES:
            return Verdict(WRONG, verdict.expected, "Нужен артикль: der / die / das"), False
    return verdict, False


def leitner(box: int, ok: bool, now: datetime) -> tuple[int, datetime]:
    """The word's box and when to ask it again after an answer."""
    if not ok:
        return 1, now + WRONG_WAIT
    box = min(max(box, 0) + 1, max(INTERVALS))
    return box, now + INTERVALS[box]


def level_up(results: Sequence[str]) -> bool:
    """The last ``LEVEL_WINDOW`` answers of the current level (newest first) earn the next level."""
    recent = list(results)[:LEVEL_WINDOW]
    if len(recent) < LEVEL_WINDOW:
        return False
    right = sum(1 for r in recent if r != "wrong")
    return right / len(recent) >= LEVEL_SHARE
