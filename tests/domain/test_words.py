"""The shipped cluster data: loader, lookups, integrity and the old words (TC-C01, TC-C05)."""
import json
import re
from datetime import date
from pathlib import Path

import pytest

from app.domain import words as data
from app.domain.cluster_checks import check_clusters, mentions
from app.domain.clock import day_number_of
from app.domain.relations import relation_for
from app.domain.words import (
    ALLOWED,
    CLUSTERS,
    RELATION_TYPES,
    START_DAY,
    TOTAL_WORDS,
    WORDS,
    WordEntry,
    cluster_for_day,
    cluster_of,
    entry_for,
    is_allowed_guess,
)

from app.services.speech import CLIPS

FRONTEND_AUDIO = Path(__file__).resolve().parents[3] / "english-tutor" / "public" / "audio"
LEGACY = json.loads((Path(__file__).resolve().parent.parent / "fixtures" / "legacy_words.json").read_text(encoding="utf-8"))


def test_words_are_unique_five_letter_words_with_meaning_and_example():
    words = [w.word for w in WORDS]
    assert len(set(words)) == len(words)
    for w in WORDS:
        assert re.fullmatch(r"[a-z]{5}", w.word), w.word
        assert len(w.meaning) > 5, w.word
        assert w.word[:4] in w.example.lower(), w.word
        assert w.syllables and w.ipa and w.pos and w.synonyms, w.word


def test_the_loader_exposes_clusters_words_and_day_lookup():  # TC-C01
    last = len(CLUSTERS) - 1
    for i in (0, 1, last):
        assert cluster_for_day(START_DAY + i) is CLUSTERS[i]
    assert cluster_for_day(START_DAY - 1) is None
    assert cluster_for_day(START_DAY + len(CLUSTERS)) is None
    expected = [e for c in CLUSTERS for e in (c.daily, *(r.entry for r in c.related))]
    assert list(WORDS) == expected  # each cluster's daily word first, then its related words, in file order
    assert TOTAL_WORDS == len(WORDS) == sum(1 + len(c.related) for c in CLUSTERS)
    for c in CLUSTERS:
        assert cluster_of(c.daily.word) is c
        assert all(cluster_of(r.entry.word) is c for r in c.related)
    assert cluster_of("zzzzz") is None


def test_every_list_word_is_an_allowed_guess_and_nonsense_is_not():  # TC-C01
    assert all(is_allowed_guess(w.word) for w in WORDS)
    assert not is_allowed_guess("zzzzz")
    assert all(re.fullmatch(r"[a-z]{5}", g) for g in ALLOWED)


def test_entry_lookup_is_by_exact_spelling():  # TC-C01
    entry = entry_for("adapt")
    assert entry is not None and entry.pos == "verb" and entry.ipa == "/əˈdæpt/"
    assert entry_for("ADAPT") is None
    assert entry_for("zzzzz") is None


def test_the_schedule_starts_on_the_agreed_nepal_date():  # TC-C01
    assert data.START_DATE == date(2026, 12, 2)
    assert START_DAY == day_number_of(date(2026, 12, 2))
    assert RELATION_TYPES == ("synonym", "antonym", "word family", "same topic", "used together")


def test_the_shipped_clusters_pass_the_content_checks_and_keep_every_old_word():  # TC-C05
    legacy_words = [w["word"] for w in LEGACY]
    assert len(legacy_words) == 51
    assert check_clusters(CLUSTERS, ALLOWED, RELATION_TYPES, legacy_words) == []
    assert all(len(c.related) <= 4 for c in CLUSTERS)


def test_every_old_word_keeps_its_entry_field_for_field():  # TC-C05
    for old in LEGACY:
        assert entry_for(old["word"]) == WordEntry(**{**old, "synonyms": tuple(old["synonyms"])}), old["word"]


def test_the_guess_dictionary_keeps_its_size():
    assert len(ALLOWED) >= 12_578


def test_the_first_batch_has_the_agreed_size():  # TC-C12
    assert len(CLUSTERS) == 60 and TOTAL_WORDS == 300
    assert len({c.id for c in CLUSTERS}) == 60


@pytest.mark.skipif(not FRONTEND_AUDIO.is_dir(), reason="the frontend repo is not checked out next to the backend")
def test_every_word_has_its_three_clips():  # TC-C12
    missing = [
        f"{w.word}-{clip}.mp3"
        for w in WORDS
        for clip in CLIPS
        if not (FRONTEND_AUDIO / f"{w.word}-{clip}.mp3").is_file() or (FRONTEND_AUDIO / f"{w.word}-{clip}.mp3").stat().st_size == 0
    ]
    assert missing == [], f"{len(missing)} clips are missing; run scripts.generate_audio (it makes only the missing ones)"


def test_playing_a_practice_word_first_never_shows_the_daily_word_anywhere():  # TC-C31 (the leak rule, on the shipped data)
    """Everything a player can read about a practice word before the daily word is learned: its clue, its finished entry
    and its relation block. The daily word, in any common form, must be in none of it."""
    for c in CLUSTERS:
        for r in c.related:
            e = r.entry
            rel = relation_for(c, e.word, {e.word}, past=False)  # only this practice word is learned
            shown = " ".join([e.pos, e.syllables, e.ipa, e.meaning, e.example, *e.synonyms, rel.theme, rel.type or "", rel.note or "", rel.daily_word or "", *rel.learned_in_cluster])
            assert not mentions(shown, c.daily.word), f"{c.id}: {e.word} shows the daily word {c.daily.word!r}"
            assert rel.note is None and rel.daily_word is None


def test_no_clue_contains_its_own_answer():  # TC-C31
    for w in WORDS:
        assert not mentions(w.meaning, w.word), f"the meaning of {w.word!r} contains the word"
