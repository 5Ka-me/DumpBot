"""The AI side of the German exercises (docs/features/german.md §2): making sentence / grammar exercises, checking an
answer that matches no sample, free practice, new vocabulary. Every call goes through the extraction fallback ladder
(``extract.structured``) and is recorded in ``ai_usage`` with a ``de_*`` purpose."""

from __future__ import annotations

import json
import random
from typing import TYPE_CHECKING, Final, Literal

from pydantic import Field, field_validator

from dumpbot.ai.extract import structured
from dumpbot.ai.schemas import _S

if TYPE_CHECKING:
    from collections.abc import Sequence

    from dumpbot.ai.client import ChutesClient
    from dumpbot.config import Settings

TOPICS: Final[tuple[str, ...]] = (
    "семья",
    "еда и напитки",
    "город",
    "работа",
    "погода",
    "покупки",
    "дом и квартира",
    "время и день",
    "транспорт",
    "хобби",
    "здоровье",
    "путешествия",
    "друзья",
    "учёба",
)

GRAMMAR_TOPICS: Final[tuple[str, ...]] = (
    "Akkusativ: определённый и неопределённый артикль (den, einen)",
    "Dativ после предлогов mit, bei, von, zu, aus, nach",
    "Dativ: личные местоимения (mir, dir, ihm, ihr)",
    "Perfekt с haben",
    "Perfekt с sein (глаголы движения)",
    "модальные глаголы (können, müssen, wollen, dürfen) и порядок слов",
    "отделяемые глаголы (aufstehen, einkaufen, anrufen, mitkommen)",
    "притяжательные местоимения (mein, dein, sein, ihr) в нужном падеже",
    "Wechselpräpositionen: in / auf / an + Akkusativ или Dativ",
    "отрицание: nicht или kein",
    "порядок слов: глагол на втором месте после наречия времени",
)


class GenSentence(_S):
    de: str = Field(min_length=1, max_length=160)
    ru: str = Field(min_length=1, max_length=200)


class GenGrammar(_S):
    question: str = Field(min_length=1, max_length=200, description="German sentence with one gap ___ and a cue")
    hint: str = Field("", max_length=120, description="Russian instruction")
    answers: list[str] = Field(min_length=1, max_length=4, description="gap fillers, then the full sentence")
    explanation: str = Field("", max_length=300, description="Russian, the rule in 1-2 sentences")


class CheckOut(_S):
    verdict: Literal["right", "almost", "wrong"]
    correct: str = Field("", max_length=200)
    explanation: str = Field("", max_length=300)


class FreeOut(_S):
    lang: Literal["de", "ru", "other"]
    ok: bool = True
    german: str = Field("", max_length=400, description="the correct German version")
    russian: str = Field("", max_length=400, description="the Russian meaning")
    explanation: str = Field("", max_length=500)


class VocabWord(_S):
    de: str = Field(min_length=1, max_length=60)
    article: Literal["der", "die", "das"] | None = None
    plural: str | None = Field(None, max_length=60)
    ru: str = Field(min_length=1, max_length=120)
    pos: Literal["noun", "verb", "adj", "adv", "phrase", "other"]
    forms: list[str] = Field(default_factory=list, max_length=6)

    @field_validator("de", "ru")
    @classmethod
    def _trim(cls, v: str) -> str:
        return " ".join(v.split())


class VocabOut(_S):
    words: list[VocabWord] = Field(default_factory=list, max_length=40)


SENTENCE_PROMPT: Final = """You write ONE short sentence for a Russian-speaking beginner learning German.
Level 4: 4-8 words, present tense (Präsens), simple main clause, everyday vocabulary (CEFR A1).
The German must be perfectly correct standard German. ru = a natural Russian translation.
Return JSON {"de": "...", "ru": "..."} only."""

GRAMMAR_PROMPT: Final = """You make ONE fill-the-gap exercise for a Russian-speaking learner of German (CEFR A1-A2).
question: a short German sentence (4-10 words) with one gap "___" (two only for Perfekt or a separable verb) and,
in parentheses at the end, the base form to use, e.g. "Ich sehe ___ Hund. (der)" or
"Wir ___ gestern ins Kino ___. (gehen)".
hint: a short instruction in Russian ("Поставь артикль в Akkusativ").
answers: every correct gap filler (exactly what replaces ___, two gaps joined by a space), then the complete correct
sentence as the last entry.
explanation: the rule in Russian, 1-2 short sentences.
Everything must be correct standard German. Return JSON only."""

CHECK_PROMPT: Final = """You check a beginner's answer to a German exercise (the learner speaks Russian).
Be fair: accept any answer that is correct and keeps the meaning, even when it differs from the sample answers.
Case and punctuation do not matter.
verdict: "right"; "almost" = the meaning is right but there is one small slip (a missing umlaut, a wrong ending or
article in an otherwise right answer); "wrong" otherwise.
correct: the best correct answer (the learner's own if it is right).
explanation: in Russian, 1-2 short sentences about the learner's mistake; empty when right.
Return JSON only."""

FREE_PROMPT: Final = """A Russian-speaking beginner learning German sends a phrase.
If it is German (lang "de"): ok = whether it is correct; german = the corrected phrase (the same if ok);
russian = its Russian meaning; explanation = in Russian, short: what was wrong and why (empty if ok).
If it is Russian (lang "ru") or another language ("other"): german = a simple, natural German translation;
russian = the phrase itself; ok = true; explanation = in Russian, one short note on a word or grammar point worth
noticing (may be empty).
Return JSON only."""

VOCAB_PROMPT: Final = """Make a list of {n} NEW German words for a Russian-speaking beginner (CEFR {cefr}).
Do not repeat any word of the KNOWN list. Useful everyday words only.
About half nouns (de without the article; article der/die/das; plural = the plural form or null if not used),
a quarter verbs (not separable; forms = present tense for ich, du, er/sie/es, wir, ihr, sie — exactly 6),
the rest adjectives and adverbs (forms empty).
ru: Russian translations, up to 3 variants separated by "; ".
Everything must be correct standard German. Return JSON {{"words": [...]}} only."""


def _user(lines: dict[str, object]) -> str:
    return "\n".join(f"{k} {v}" for k, v in lines.items() if v not in (None, "", []))


async def make_sentence(
    client: ChutesClient, settings: Settings, words: Sequence[str], rnd: random.Random
) -> GenSentence:
    topic = rnd.choice(TOPICS)
    user = _user({"TOPIC": topic, "USE SOME OF THESE WORDS": ", ".join(words)})
    out, _ = await structured(
        client,
        settings,
        [{"role": "system", "content": SENTENCE_PROMPT}, {"role": "user", "content": user}],
        purpose="de_gen",
        out_cls=GenSentence,
        schema_name="sentence",
        temperature=0.9,
    )
    return out


async def make_grammar(client: ChutesClient, settings: Settings, rnd: random.Random) -> GenGrammar:
    topic = rnd.choice(GRAMMAR_TOPICS)
    user = _user({"TOPIC": topic, "THEME": rnd.choice(TOPICS)})
    out, _ = await structured(
        client,
        settings,
        [{"role": "system", "content": GRAMMAR_PROMPT}, {"role": "user", "content": user}],
        purpose="de_gen",
        out_cls=GenGrammar,
        schema_name="grammar",
        temperature=0.9,
    )
    return out


async def check_answer(client: ChutesClient, settings: Settings, data: dict, answer: str) -> CheckOut:
    exercise = " ".join(str(data.get(k) or "") for k in ("prompt", "show")).strip()
    user = _user(
        {
            "EXERCISE": exercise,
            "HINT": data.get("hint"),
            "ANSWER LANGUAGE": "Russian" if data.get("lang") == "ru" else "German",
            "SAMPLE ANSWERS": json.dumps(data.get("expected") or [], ensure_ascii=False),
            "LEARNER ANSWER": answer.strip()[:500],
        }
    )
    out, _ = await structured(
        client,
        settings,
        [{"role": "system", "content": CHECK_PROMPT}, {"role": "user", "content": user}],
        purpose="de_check",
        out_cls=CheckOut,
        schema_name="check",
    )
    return out


async def free_practice(client: ChutesClient, settings: Settings, text: str) -> FreeOut:
    out, _ = await structured(
        client,
        settings,
        [{"role": "system", "content": FREE_PROMPT}, {"role": "user", "content": text.strip()[:1000]}],
        purpose="de_free",
        out_cls=FreeOut,
        schema_name="practice",
    )
    return out


def cefr(level: int) -> str:
    return "A1" if level <= 2 else "A1-A2" if level == 3 else "A2"


async def new_words(
    client: ChutesClient, settings: Settings, known: Sequence[str], level: int, n: int = 25
) -> list[VocabWord]:
    system = VOCAB_PROMPT.format(n=n, cefr=cefr(level))
    out, _ = await structured(
        client,
        settings,
        [{"role": "system", "content": system}, {"role": "user", "content": "KNOWN " + ", ".join(known)}],
        purpose="de_vocab",
        out_cls=VocabOut,
        schema_name="vocabulary",
        temperature=0.7,
    )
    return out.words
