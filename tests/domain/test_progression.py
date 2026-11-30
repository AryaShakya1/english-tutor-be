"""Streaks, XP, levels, badges (TC-030, 031, 032, 033 and the streak cases)."""
from dataclasses import replace

import pytest

from app.domain.progression import (
    BADGES,
    Stats,
    finish_game,
    level_for,
    live_streak,
    record_daily,
    xp_for,
)
from app.domain.words import WORDS

TOTAL = len(WORDS)


# --- streaks
def test_counts_consecutive_daily_wins_and_resets_on_a_loss():
    s = record_daily(None, day=10, won=True, word="adapt")
    s = record_daily(s, day=11, won=True, word="grant")
    assert (s.streak, s.best, s.played, s.wins) == (2, 2, 2, 2)
    s = record_daily(s, day=12, won=False, word="lucid")
    assert (s.streak, s.best, s.played, s.wins) == (0, 2, 3, 2)
    assert s.learned == ("adapt", "grant", "lucid")


def test_a_skipped_day_restarts_the_streak_at_one():
    s = record_daily(None, day=10, won=True, word="adapt")
    s = record_daily(s, day=12, won=True, word="grant")
    assert s.streak == 1


def test_a_stale_streak_shows_as_zero():
    s = Stats(streak=4, last_win_day=10, best=4)
    assert live_streak(s, 10) == 4
    assert live_streak(s, 11) == 4
    assert live_streak(s, 12) == 0
    assert live_streak(None, 12) == 0
    assert live_streak(Stats(), 12) == 0


# --- XP (TC-030)
def test_xp_table():
    assert xp_for(mode="daily", won=True, tries=1, streak=1) == 170
    assert xp_for(mode="daily", won=True, tries=6, streak=1) == 70
    assert xp_for(mode="daily", won=True, tries=6, streak=30) == 130
    assert xp_for(mode="practice", won=True, tries=4, streak=9) == 50
    assert xp_for(mode="daily", won=False, tries=6) == 10


@pytest.mark.parametrize("tries", range(1, 7))
def test_xp_formulas_for_every_try_count(tries):
    assert xp_for(mode="practice", won=True, tries=tries) == round((60 + 20 * (6 - tries)) / 2)
    for streak in (0, 3, 7, 10):
        assert xp_for(mode="daily", won=True, tries=tries, streak=streak) == 60 + 20 * (6 - tries) + 10 * min(streak, 7)


def test_a_paid_hint_costs_30_xp_never_below_zero():
    assert xp_for(mode="daily", won=True, tries=5, streak=1, hints=1) == 60
    assert xp_for(mode="practice", won=True, tries=6, hints=1) == 0
    assert xp_for(mode="daily", won=False, tries=6, hints=1) == 0
    r = finish_game(Stats(xp=100), mode="daily", day=3, won=False, word="merit", tries=6, total=51, hints=1)
    assert (r.gained, r.hint_cost, r.stats.xp) == (0, 10, 100)


# --- levels (TC-031)
@pytest.mark.parametrize(
    "xp,level",
    [(0, 1), (199, 1), (200, 2), (499, 2), (500, 3), (3499, 5), (3500, 6), (99_999, 6)],
)
def test_level_boundaries(xp, level):
    assert level_for(xp).level == level


def test_levels_have_progress_towards_the_next_and_stop_at_the_top():
    assert level_for(0) == replace(level_for(0), level=1, next=200, progress=0)
    lv = level_for(350)
    assert (lv.level, lv.name, lv.progress) == (2, "Word explorer", 0.5)
    top = level_for(99_999)
    assert (top.level, top.next, top.progress) == (6, None, 1)


# --- finish_game, badges (TC-032, TC-033)
def test_first_daily_win_in_two_tries_unlocks_three_badges_once():
    r = finish_game(None, mode="daily", day=5, won=True, word="merit", tries=2, total=51)
    assert [b.id for b in r.unlocked] == ["first-word", "no-hints", "sharp-eye"]
    assert r.gained == 150 and not r.level_up
    again = finish_game(r.stats, mode="daily", day=6, won=True, word="grant", tries=1, total=51)
    assert again.unlocked == ()
    assert again.level_up  # 150 + 180 crosses 200


def test_practice_adds_learned_words_and_xp_but_not_the_streak():
    start = Stats(streak=2, last_win_day=4, best=2)
    r = finish_game(start, mode="practice", day=11, won=True, word="lucid", tries=5, total=51)
    assert (r.stats.streak, r.stats.played, r.stats.learned, r.stats.xp) == (2, 0, ("lucid",), 40)


def test_streak_and_last_word_unlock_their_badges():
    learned = tuple(w.word for w in WORDS[:50])
    start = Stats(streak=2, best=2, last_win_day=9, learned=learned, badges=("first-word", "words-10", "words-25"))
    r = finish_game(start, mode="daily", day=10, won=True, word=WORDS[50].word, tries=5, total=TOTAL)
    assert [b.id for b in r.unlocked] == ["streak-3", "words-all"]


def test_seven_day_streak_and_ten_and_twenty_five_words():
    start = Stats(streak=6, best=6, last_win_day=9, learned=tuple(f"w{i}" for i in range(9)), badges=("first-word", "streak-3"))
    r = finish_game(start, mode="daily", day=10, won=True, word="w9", tries=6, total=TOTAL)
    assert [b.id for b in r.unlocked] == ["streak-7", "words-10"]
    start = Stats(learned=tuple(f"w{i}" for i in range(24)), badges=("first-word", "words-10"))
    r = finish_game(start, mode="practice", day=1, won=False, word="w24", tries=6, total=TOTAL)
    assert [b.id for b in r.unlocked] == ["words-25"]


def test_buying_a_hint_rules_out_the_no_hints_badge():
    r = finish_game(None, mode="daily", day=5, won=True, word="merit", tries=2, total=51, hints=1)
    assert [b.id for b in r.unlocked] == ["first-word", "sharp-eye"]
    assert r.hint_cost == 30


def test_level_up_flag():
    up = finish_game(Stats(xp=190), mode="daily", day=1, won=False, word="merit", tries=6, total=TOTAL)
    assert up.stats.xp == 200 and up.level_up
    no = finish_game(Stats(xp=100), mode="daily", day=1, won=False, word="merit", tries=6, total=TOTAL)
    assert not no.level_up


def test_badge_table_ids_are_unique_and_complete():
    assert [b.id for b in BADGES] == [
        "first-word", "no-hints", "sharp-eye", "streak-3", "streak-7", "words-10", "words-25", "words-all",
    ]
