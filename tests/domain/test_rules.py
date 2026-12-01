"""Scoring, input, which word, and hints (TC-010, 011, 014, 015, 016, 024, 025, 034, 035)."""
from datetime import UTC, datetime
from types import SimpleNamespace

from app.domain.clock import next_daily_at, npt_day_number
from app.domain.rules import (
    free_hint_positions,
    next_hint_index,
    normalize_guess,
    next_practice_word,
    reveal_letters,
    score_guess,
)
from app.domain.words import CLUSTERS, WORDS


# --- scoring (TC-014, TC-015)
def test_marks_exact_misplaced_and_absent_letters():
    assert score_guess("trace", "crate") == ["near", "hit", "hit", "near", "hit"]
    assert score_guess("adopt", "adapt") == ["hit", "hit", "miss", "hit", "hit"]
    assert score_guess("zzzzz", "adapt") == ["miss"] * 5


def test_repeated_guess_letter_is_near_only_as_often_as_the_answer_has_it():
    # answer has one 'e': only the first of the guess's three 'e's is near
    assert score_guess("eerie", "tread") == ["near", "miss", "near", "miss", "miss"]


def test_exact_match_beats_an_earlier_misplaced_copy():
    assert score_guess("lolly", "hello") == ["miss", "near", "hit", "hit", "miss"]
    assert score_guess("abbey", "kebab") == ["near", "near", "hit", "near", "miss"]


def test_all_hits_for_the_answer():
    assert score_guess("adapt", "adapt") == ["hit"] * 5


# --- input (TC-016)
def test_accepts_five_letters_in_any_case():
    assert normalize_guess(" AdApT ") == "adapt"


def test_rejects_wrong_length_digits_accents_and_non_strings():
    for bad in ("adap", "adapts", "ad4pt", "café!", "ad pt", "", None, 12345, ["adapt"]):
        assert normalize_guess(bad) is None, bad


# --- which word (TC-010, TC-011, TC-034, TC-035)
def test_day_changes_at_nepal_midnight_not_utc_midnight():
    before = npt_day_number(datetime(2026, 11, 24, 18, 14, 59, tzinfo=UTC))  # 23:59:59 NPT
    after = npt_day_number(datetime(2026, 11, 24, 18, 15, 0, tzinfo=UTC))  # 00:00 NPT
    assert after == before + 1
    # UTC midnight is mid-morning in Nepal: not a rollover
    assert npt_day_number(datetime(2026, 11, 24, 0, 0, tzinfo=UTC)) == npt_day_number(datetime(2026, 11, 24, 12, 0, tzinfo=UTC))


def test_day_number_needs_a_timezone():
    import pytest

    with pytest.raises(ValueError):
        npt_day_number(datetime(2026, 11, 24, 6, 0))


def test_next_daily_at_is_the_next_nepal_midnight():
    now = datetime(2026, 11, 24, 6, 0, tzinfo=UTC)
    nxt = next_daily_at(npt_day_number(now))
    assert nxt == datetime(2026, 11, 24, 18, 15, tzinfo=UTC)
    assert npt_day_number(nxt) == npt_day_number(now) + 1


def test_free_first_letter_appears_only_after_three_wrong_guesses():
    assert free_hint_positions("merit", ["trend", "grasp"]) == []
    assert free_hint_positions("merit", ["trend", "grasp", "lucid"]) == [0]
    assert free_hint_positions("merit", ["merit"]) == []  # the answer is not a wrong guess


def test_paid_hint_reveals_the_leftmost_letter_not_shown_or_placed():
    misses = ["trend", "grasp", "plumb"]  # no letter of these is in the right place for "merit"
    assert next_hint_index("merit", misses, [0]) == 1  # free first letter already shown
    assert next_hint_index("merit", [*misses, "berry"], [0]) == 3  # e and r already placed
    assert next_hint_index("merit", ["mxxxx"], []) == 1  # m placed by a guess
    assert next_hint_index("merit", [*misses, "xerit"], [0]) is None


def test_paid_hint_skips_the_first_letter_while_the_free_one_is_still_to_come():
    assert next_hint_index("merit", [], []) == 1  # bought before any guess
    assert next_hint_index("merit", ["trend"], [1]) == 2
    assert next_hint_index("merit", ["xerit"], []) == 0  # only the first letter is left


def test_reveal_letters_shows_only_the_given_positions():
    assert reveal_letters("merit", [0, 3]) == ["m", None, None, "i", None]


def test_the_next_practice_word_is_the_next_unlearned_related_word_in_order():  # TC-C16
    cluster = CLUSTERS[0]
    r = [x.entry.word for x in cluster.related]
    assert next_practice_word(cluster, set()) == r[0]
    assert next_practice_word(cluster, {r[0]}) == r[1]
    assert next_practice_word(cluster, {r[0], r[2]}) == r[1]  # a gap is filled first: file order, skipping only learned words
    assert next_practice_word(cluster, set(r)) is None
    assert next_practice_word(cluster, {cluster.daily.word}) == r[0]  # the daily word being learned does not move it


def test_the_next_practice_word_is_never_the_daily_word_and_short_clusters_end_sooner():  # TC-C16
    from dataclasses import replace

    short = replace(CLUSTERS[0], related=CLUSTERS[0].related[:2])
    r = [x.entry.word for x in short.related]
    assert [next_practice_word(short, set(r[:i])) for i in range(3)] == [r[0], r[1], None]
    assert all(next_practice_word(c, set()) != c.daily.word for c in CLUSTERS)
