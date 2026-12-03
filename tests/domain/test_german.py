"""German exercises, the pure part (docs/features/german.md §2): the vocabulary, answer checking, building
exercises, Leitner and the level rule."""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import pytest

from dumpbot.domain.german import bank, check, make

T0 = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)


@dataclass
class W:
    id: int
    de: str
    ru: str
    pos: str
    article: str | None = None
    plural: str | None = None
    forms: tuple[str, ...] | None = None
    level: int = 1


HUND = W(1, "Hund", "собака; пёс", "noun", "der", "Hunde")
KATZE = W(2, "Katze", "кошка", "noun", "die", "Katzen")
HAUS = W(3, "Haus", "дом", "noun", "das", "Häuser")
BUCH = W(4, "Buch", "книга", "noun", "das", "Bücher")
STRASSE = W(5, "Straße", "улица", "noun", "die", "Straßen")
SPRECHEN = W(
    6, "sprechen", "говорить", "verb", forms=("spreche", "sprichst", "spricht", "sprechen", "sprecht", "sprechen")
)
GUT = W(7, "gut", "хороший; хорошо", "adj")
POOL = [HUND, KATZE, HAUS, BUCH, STRASSE]


# --- the vocabulary ----------------------------------------------------------------------------------------------


def test_bank_is_consistent() -> None:
    words = bank.words()
    assert len(words) > 400
    assert len({(w.de, w.pos) for w in words}) == len(words)
    for w in words:
        assert w.pos in bank.POS and 1 <= w.level <= 3 and w.ru.strip()
        if w.pos == "noun":
            assert w.article in bank.ARTICLES and w.de[0].isupper()
        if w.pos == "verb":
            assert w.forms is not None and len(w.forms) == len(bank.PERSONS)
    assert sum(1 for w in words if w.level == 1) > 150


def test_bank_irregular_forms() -> None:
    by = {(w.de, w.pos): w for w in bank.words()}
    assert by[("sein", "verb")].forms == ("bin", "bist", "ist", "sind", "seid", "sind")
    assert by[("fahren", "verb")].forms[2] == "fährt"
    assert by[("Buch", "noun")].plural == "Bücher"


# --- checking ----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("answer", "result"),
    [
        ("Straße", "right"),
        ("straße", "right"),
        ("die Straße", "right"),
        ("  Straße! ", "right"),
        ("Strasse", "almost"),
        ("Strase", "almost"),
        ("der Straße", "wrong"),
        ("Haus", "wrong"),
        ("", "wrong"),
    ],
)
def test_check_de(answer: str, result: str) -> None:
    assert check.check_de(answer, ["Straße"], article="die").result == result


def test_check_de_strict_spelling() -> None:
    assert check.check_de("Strasse", ["Straße"], strict=True).result == "wrong"
    assert check.check_de("Strase", ["Straße"], strict=True).result == "wrong"
    assert check.check_de("Straße", ["Straße"], strict=True).result == "right"


def test_check_de_reminds_of_the_capital_letter() -> None:
    verdict = check.check_de("hund", ["Hund"], article="der")
    assert verdict.result == "right" and verdict.note
    assert verdict.expected == "der Hund"


def test_check_de_short_words_need_no_typo_leniency() -> None:
    assert check.check_de("bon", ["bin"]).result == "wrong"


@pytest.mark.parametrize(
    ("answer", "result"),
    [("собака", "right"), ("Пёс", "right"), ("пес", "right"), ("собак", "almost"), ("кошка", "wrong")],
)
def test_check_ru(answer: str, result: str) -> None:
    assert check.check_ru(answer, "собака; пёс").result == result


def test_ru_variants_make_parentheses_optional() -> None:
    assert check.ru_variants("жить (проживать); обитать") == ["жить (проживать)", "жить", "обитать"]


def test_check_sentence() -> None:
    assert check.check_sentence("ich habe hunger", ["Ich habe Hunger."]).result == "right"
    assert check.check_sentence("Ich bin mude", ["Ich bin müde."]).result == "almost"
    assert check.check_sentence("Ich bin hungrig", ["Ich habe Hunger."]) is None


def test_distance_counts_a_transposition_as_one() -> None:
    assert check.distance("hnud", "hund") == 1
    assert check.distance("abc", "abcdef") == 3


# --- building ----------------------------------------------------------------------------------------------------


def test_pick_ru_has_four_distinct_options_with_the_right_one() -> None:
    data = make.build_word("pick_ru", HUND, POOL, random.Random(1))
    assert data["show"] == "der Hund"
    assert len(data["options"]) == 4 and len(set(data["options"])) == 4
    assert data["options"][data["correct"]] == "собака"
    assert make.option_verdict(data, data["correct"]).result == "right"
    assert make.option_verdict(data, (data["correct"] + 1) % 4).result == "wrong"


def test_pick_de_options_carry_articles() -> None:
    data = make.build_word("pick_de", KATZE, POOL, random.Random(2))
    assert data["show"] == "кошка"
    assert data["options"][data["correct"]] == "die Katze"
    verdict, ai = make.judge(data, "Katze")
    assert verdict.result == "right" and not ai


def test_article_exercise() -> None:
    data = make.build_word("article", HAUS, POOL, random.Random(3))
    assert data["options"] == ["der", "die", "das"]
    assert data["correct"] == 2
    assert make.judge(data, "das")[0].result == "right"
    assert make.judge(data, "der")[0].result == "wrong"


def test_type_de_takes_the_word_with_or_without_the_article() -> None:
    data = make.build_word("type_de", HUND, POOL, random.Random(4))
    assert make.judge(data, "Hund")[0].result == "right"
    assert make.judge(data, "der Hund")[0].result == "right"
    assert make.judge(data, "die Hund")[0].result == "wrong"


def test_spell_is_strict_and_needs_the_article() -> None:
    data = make.build_word("spell", STRASSE, POOL, random.Random(5))
    assert make.judge(data, "die Straße")[0].result == "right"
    assert make.judge(data, "die Strasse")[0].result == "wrong"
    assert make.judge(data, "Straße")[0].result == "wrong"


def test_type_ru_falls_back_to_the_ai_when_nothing_matches() -> None:
    data = make.build_word("type_ru", HUND, POOL, random.Random(6))
    assert make.judge(data, "пёс") == (make.judge(data, "пёс")[0], False)
    verdict, ai = make.judge(data, "псина")
    assert verdict.result == "wrong" and ai


def test_plural_and_conj() -> None:
    data = make.build_word("plural", BUCH, POOL, random.Random(7))
    assert make.judge(data, "die Bücher")[0].result == "right"
    assert make.judge(data, "Buecher")[0].result == "almost"
    conj = make.build_word("conj", SPRECHEN, [SPRECHEN], random.Random(8))
    pronoun = conj["show"].split(" ")[0]
    form = dict(zip([p.split("/")[0] for p in bank.PERSONS], SPRECHEN.forms, strict=True))[pronoun]
    assert make.judge(conj, form)[0].result == "right"


def test_fits() -> None:
    assert make.fits("plural", HUND)
    assert not make.fits("plural", W(9, "Milch", "молоко", "noun", "die"))
    assert make.fits("conj", SPRECHEN) and not make.fits("conj", HUND)
    assert not make.fits("article", GUT)
    assert not make.fits("sentence", HUND)


def test_sentence_and_order() -> None:
    order = make.build_sentence("order", "Ich trinke Tee.", "Я пью чай.", random.Random(9))
    assert sorted(order["show"].split(" / ")) == sorted(["Ich", "trinke", "Tee"])
    assert make.judge(order, "ich trinke Tee")[0].result == "right"
    assert make.judge(order, "Tee trinke ich")[1] is True  # maybe right: the AI decides
    tr = make.build_sentence("sentence", "Ich trinke Tee.", "Я пью чай.", random.Random(10))
    assert tr["lang"] in ("de", "ru") and tr["ai"]


def test_grammar_gap_accepts_the_filler_or_the_sentence() -> None:
    data = make.build_grammar("Ich sehe ___ Hund. (der)", "Akkusativ", ["den", "Ich sehe den Hund."], "der → den")
    assert make.judge(data, "den")[0].result == "right"
    assert make.judge(data, "Ich sehe den Hund")[0].result == "right"
    verdict, ai = make.judge(data, "dem")
    assert verdict.result == "wrong" and ai


def test_pick_type_mixes_lower_levels() -> None:
    rnd = random.Random(11)
    levels = [make.TYPES[make.pick_type(3, rnd)] for _ in range(1000)]
    share = levels.count(3) / len(levels)
    assert 0.62 < share < 0.78
    assert set(levels) == {1, 2, 3}
    assert {make.TYPES[make.pick_type(1, rnd)] for _ in range(50)} == {1}


def test_fallback_type_is_a_word_type() -> None:
    assert make.fallback_type(5, random.Random(1)) not in make.AI_TYPES


# --- progress ----------------------------------------------------------------------------------------------------


def test_leitner() -> None:
    assert make.leitner(0, True, T0) == (1, T0 + timedelta(days=1))
    assert make.leitner(3, True, T0) == (4, T0 + timedelta(days=14))
    assert make.leitner(5, True, T0) == (5, T0 + timedelta(days=30))
    assert make.leitner(4, False, T0) == (1, T0 + make.WRONG_WAIT)


def test_level_up_needs_twenty_answers_at_95_percent() -> None:
    assert not make.level_up(["right"] * 19)
    assert make.level_up(["right"] * 19 + ["wrong"])
    assert not make.level_up(["right"] * 18 + ["wrong"] * 2)
    assert make.level_up(["almost"] * 20)
    assert make.level_up(["right"] * 20 + ["wrong"] * 5)  # only the newest 20 count


# --- review fixes --------------------------------------------------------------------------------------------------


def test_a_phrase_starting_with_das_is_not_an_article() -> None:
    assert check.check_de("das macht nichts", ["Das macht nichts"]).result == "right"


def test_another_form_of_the_word_is_wrong_not_almost() -> None:
    apfel = W(10, "Apfel", "яблоко", "noun", "der", "Äpfel")
    plural = make.build_word("plural", apfel, POOL, random.Random(1))
    assert make.judge(plural, "Apfel")[0].result == "wrong"
    assert make.judge(plural, "die Aepfel")[0].result == "almost"
    zimmer = W(11, "Zimmer", "комната", "noun", "das", "Zimmer")
    assert make.judge(make.build_word("plural", zimmer, POOL, random.Random(1)), "die Zimmer")[0].result == "right"
    for seed in range(12):
        conj = make.build_word("conj", SPRECHEN, [SPRECHEN], random.Random(seed))
        right = conj["expected"][0]
        for form in set(SPRECHEN.forms or ()) - {right}:
            assert make.judge(conj, form)[0].result == "wrong", (conj["show"], form)
        assert make.judge(conj, right)[0].result == "right"


def test_conj_tells_they_from_she() -> None:
    shows = {make.build_word("conj", SPRECHEN, [SPRECHEN], random.Random(s))["show"] for s in range(40)}
    assert "sie (они) ___ (sprechen)" in shows
    assert not any(s.startswith("sie ___") for s in shows)


def test_no_wrong_option_shares_the_meaning() -> None:
    laden = W(20, "Laden", "лавка; магазин", "noun", "der", "Läden")
    geschaeft = W(21, "Geschäft", "магазин; дело", "noun", "das", "Geschäfte")
    for seed in range(20):
        for kind in ("pick_ru", "pick_de"):
            data = make.build_word(kind, laden, [geschaeft, *POOL], random.Random(seed))
            assert not {"das Geschäft", "магазин"} & set(data["options"])
    typed = make.build_word("type_de", laden, POOL, random.Random(1))
    assert typed["show"] == "«лавка, магазин»"


def test_a_gap_near_miss_goes_to_the_ai() -> None:
    data = make.build_grammar("Ich sehe ___ Hund. (der)", "Akkusativ", ["den", "Ich sehe den Hund."], "der → den")
    verdict, ai = make.judge(data, "der")
    assert verdict.result == "wrong" and ai
    long = make.build_grammar("Wir ___ ins Kino. (gehen)", "", ["gehen", "Wir gehen ins Kino."], "")
    verdict, ai = make.judge(long, "gehn")
    assert verdict.result == "wrong" and ai


def test_bank_meanings_of_one_pos_do_not_collide_on_the_first_one() -> None:
    from collections import Counter

    firsts = Counter((w.pos, make.first_ru(w)) for w in bank.words())
    assert [k for k, n in firsts.items() if n > 1] == []
