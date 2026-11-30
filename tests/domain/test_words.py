"""Word list integrity (TC-062 word-list cases) and conversion fidelity."""
import json
import re
from math import gcd

from app.domain.rules import STEP
from app.domain.words import ALLOWED, DATA, WORDS, entry_for, is_allowed_guess


def test_words_are_unique_five_letter_words_with_meaning_and_example():
    words = [w.word for w in WORDS]
    assert len(set(words)) == len(words)
    for w in WORDS:
        assert re.fullmatch(r"[a-z]{5}", w.word), w.word
        assert len(w.meaning) > 5, w.word
        assert w.word[:4] in w.example.lower(), w.word
        assert w.syllables and w.ipa and w.pos and w.synonyms, w.word


def test_list_length_keeps_the_daily_walk_a_full_cycle():
    assert gcd(STEP, len(WORDS)) == 1


def test_every_list_word_is_an_allowed_guess_and_nonsense_is_not():
    assert all(is_allowed_guess(w.word) for w in WORDS)
    assert not is_allowed_guess("zzzzz")
    assert all(re.fullmatch(r"[a-z]{5}", g) for g in ALLOWED)


def test_entry_lookup_is_by_exact_spelling():
    entry = entry_for("adapt")
    assert entry is not None and entry.pos == "verb" and entry.ipa == "/əˈdæpt/"
    assert entry_for("ADAPT") is None
    assert entry_for("zzzzz") is None


def test_data_files_match_what_was_converted():
    raw = json.loads((DATA / "words.json").read_text(encoding="utf-8"))
    assert len(raw) == len(WORDS) == 51
    assert len(ALLOWED) >= 12_578
