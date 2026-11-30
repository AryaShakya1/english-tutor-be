"""Game lifecycle at service level (TC-007, 009, 012, 013, 020-023, 026-029, 037, 038, 045, 046)."""
import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import Game, LearnedWord, Player
from app.domain.rules import MAX_GUESSES, daily_index
from app.domain.words import TOTAL_WORDS, WORDS
from app.services.errors import GameError
from app.services.game_service import buy_hint, start_game, submit_guess
from app.services.player_service import get_or_create_player
from tests.services.conftest import DAILY_WORD, TODAY, wrong_words


def game_row(session, game_id) -> Game:
    session.expire_all()
    return session.get(Game, game_id)


def refused(code, fn, *args, **kwargs):
    with pytest.raises(GameError) as e:
        fn(*args, **kwargs)
    assert e.value.code == code
    return e.value


# --- starting games
def test_daily_game_is_created_once_and_resumed(session, player):  # TC-007
    a = start_game(session, player, "daily", TODAY)
    b = start_game(session, player, "daily", TODAY)
    assert a.game_id == b.game_id and a.clue == b.clue
    assert session.scalar(select(func.count()).select_from(Game).where(Game.player_id == player.id)) == 1
    assert game_row(session, a.game_id).word == DAILY_WORD == WORDS[daily_index(TODAY, TOTAL_WORDS)].word


def test_the_answer_and_entry_stay_hidden_while_playing(session, player):
    view = start_game(session, player, "daily", TODAY)
    submit_guess(session, player, view.game_id, wrong_words(DAILY_WORD, 1)[0], TODAY)
    mid = buy_hint(session, player, view.game_id, TODAY)
    assert mid.entry is None and not mid.done
    assert DAILY_WORD not in repr(mid)  # the word itself is nowhere in the view


def test_resume_daily_with_progress(session, player):  # TC-009
    view = start_game(session, player, "daily", TODAY)
    guesses = wrong_words(DAILY_WORD, 2)
    for g in guesses:
        submit_guess(session, player, view.game_id, g, TODAY)
    again = start_game(session, player, "daily", TODAY)
    assert again.game_id == view.game_id
    assert [r.guess for r in again.rows] == guesses
    assert all(len(r.marks) == 5 for r in again.rows)


def test_unknown_mode_is_a_bad_request(session, player):
    refused("bad-request", start_game, session, player, "weekly", TODAY)


def test_practice_resumes_the_unfinished_game(session, player):  # TC-012
    a = start_game(session, player, "practice", TODAY)
    b = start_game(session, player, "practice", TODAY)
    assert a.game_id == b.game_id and a.day is None
    n = session.scalar(
        select(func.count()).select_from(Game).where(Game.player_id == player.id, Game.status == "in_progress")
    )
    assert n == 1


def test_practice_is_never_todays_word_and_skips_learned_words(session, player):  # TC-013
    learned = [w.word for w in WORDS if w.word != DAILY_WORD][:-2]  # leave two unlearned (plus today's)
    for w in learned:
        session.add(LearnedWord(player_id=player.id, word=w))
    session.flush()
    left = {w.word for w in WORDS} - set(learned) - {DAILY_WORD}
    for r in (0.0, 0.5, 0.99):
        session.query(Game).delete()
        view = start_game(session, player, "practice", TODAY, random=lambda r=r: r)
        assert game_row(session, view.game_id).word in left


def test_a_new_practice_game_follows_a_finished_one(session, player):
    first = start_game(session, player, "practice", TODAY)
    word = game_row(session, first.game_id).word
    submit_guess(session, player, first.game_id, word, TODAY)
    second = start_game(session, player, "practice", TODAY)
    assert second.game_id != first.game_id
    new_word = game_row(session, second.game_id).word
    assert new_word not in (word, DAILY_WORD)  # not the learned word, not today's


def test_last_mode_is_remembered_unless_told_not_to(session, player):
    start_game(session, player, "practice", TODAY)
    assert player.last_mode == "practice"
    start_game(session, player, "daily", TODAY, remember=False)
    assert player.last_mode == "practice"
    start_game(session, player, "daily", TODAY)
    assert player.last_mode == "daily"


# --- guesses
def test_not_a_word_is_refused_and_costs_no_try(session, player):  # TC-017
    view = start_game(session, player, "daily", TODAY)
    e = refused("not-a-word", submit_guess, session, player, view.game_id, "zzzzz", TODAY)
    assert e.message == '"zzzzz" is not in the word list.'
    assert game_row(session, view.game_id).guesses == []


@pytest.mark.parametrize("bad", ["abc", "adapts", 12345, None, "ad4pt"])
def test_badly_formed_guesses_are_bad_requests(session, player, bad):  # TC-018
    view = start_game(session, player, "daily", TODAY)
    e = refused("bad-request", submit_guess, session, player, view.game_id, bad, TODAY)
    assert e.message == "Guesses must be 5 letters."


def test_a_guess_is_normalised(session, player):
    view = start_game(session, player, "daily", TODAY)
    out = submit_guess(session, player, view.game_id, f"  {wrong_words(DAILY_WORD, 1)[0].upper()} ", TODAY)
    assert out.view.rows[0].guess == wrong_words(DAILY_WORD, 1)[0]


def test_guessing_after_a_win_or_a_loss_is_refused(session, player):  # TC-019
    won = start_game(session, player, "daily", TODAY)
    submit_guess(session, player, won.game_id, DAILY_WORD, TODAY)
    assert refused("bad-request", submit_guess, session, player, won.game_id, wrong_words(DAILY_WORD, 1)[0], TODAY).message == "The game was already won."

    lost = start_game(session, player, "practice", TODAY)
    answer = game_row(session, lost.game_id).word
    for g in wrong_words(answer, MAX_GUESSES):
        submit_guess(session, player, lost.game_id, g, TODAY)
    refused("bad-request", submit_guess, session, player, lost.game_id, wrong_words(answer, 1)[0], TODAY)
    assert len(game_row(session, lost.game_id).guesses) == MAX_GUESSES


def test_another_players_game_is_unknown(session, player):
    view = start_game(session, player, "daily", TODAY)
    other = get_or_create_player(session, uuid.uuid4())
    refused("unknown-puzzle", submit_guess, session, other, view.game_id, DAILY_WORD, TODAY)
    refused("unknown-puzzle", buy_hint, session, other, view.game_id, TODAY)
    refused("unknown-puzzle", submit_guess, session, player, uuid.uuid4(), DAILY_WORD, TODAY)


# --- finishing
def test_daily_win_in_two_tries_settles_the_reward(session, player):  # TC-020
    player.streak, player.best, player.last_win_day = 2, 2, TODAY - 1
    view = start_game(session, player, "daily", TODAY)
    mid = submit_guess(session, player, view.game_id, wrong_words(DAILY_WORD, 1)[0], TODAY)
    assert mid.result is None and not mid.view.done
    out = submit_guess(session, player, view.game_id, DAILY_WORD, TODAY)
    assert out.view.done and out.view.won and out.view.entry.word == DAILY_WORD
    assert out.result.gained == 60 + 20 * 4 + 10 * 3 == 170
    assert out.result.stats.streak == 3 and out.result.stats.played == 1 and out.result.stats.wins == 1
    session.expire_all()
    p = session.get(Player, player.id)
    assert (p.xp, p.streak, p.best, p.last_win_day, p.played, p.wins, p.intro_seen) == (170, 3, 3, TODAY, 1, 1, True)
    assert [b.id for b in out.result.unlocked] == ["first-word", "no-hints", "sharp-eye", "streak-3"]
    assert [w.word for w in p.learned] == [DAILY_WORD]
    assert [b.badge_id for b in p.badges] == ["first-word", "no-hints", "sharp-eye", "streak-3"]
    assert game_row(session, view.game_id).status == "won"


def test_practice_win_leaves_the_streak_alone(session, player):  # TC-021
    player.streak, player.best, player.last_win_day = 2, 2, TODAY - 1
    view = start_game(session, player, "practice", TODAY)
    word = game_row(session, view.game_id).word
    out = submit_guess(session, player, view.game_id, word, TODAY)
    assert out.result.gained == 80  # (60 + 100) / 2
    assert (out.result.stats.streak, out.result.stats.played) == (2, 0)
    assert out.result.stats.learned == (word,)


def test_loss_on_the_sixth_guess(session, player):  # TC-022
    player.streak, player.best, player.last_win_day = 4, 4, TODAY - 1
    view = start_game(session, player, "daily", TODAY)
    out = None
    for g in wrong_words(DAILY_WORD, MAX_GUESSES):
        out = submit_guess(session, player, view.game_id, g, TODAY)
    assert out.view.done and not out.view.won and out.view.entry.word == DAILY_WORD
    assert out.result.gained == 10 and out.result.stats.streak == 0 and out.result.stats.best == 4
    assert out.result.stats.learned == (DAILY_WORD,)
    assert game_row(session, view.game_id).status == "lost"


def test_the_result_comes_once_and_reopening_does_not_credit_again(session, player):  # TC-023
    view = start_game(session, player, "daily", TODAY)
    out = submit_guess(session, player, view.game_id, DAILY_WORD, TODAY)
    assert out.result is not None
    xp = out.result.stats.xp
    again = start_game(session, player, "daily", TODAY)
    assert again.done and again.won and again.entry.word == DAILY_WORD
    session.expire_all()
    assert session.get(Player, player.id).xp == xp


# --- hints
def test_buying_a_hint_reveals_one_letter(session, player):  # TC-026
    view = start_game(session, player, "daily", TODAY)
    out = buy_hint(session, player, view.game_id, TODAY)
    assert len(out.bought) == 1 and out.can_buy_hint
    assert [c for c in out.hint if c] == [DAILY_WORD[out.bought[0]]]
    assert out.bought[0] != 0  # the first letter is still to come free


def test_a_third_paid_hint_changes_nothing(session, player):  # TC-027
    view = start_game(session, player, "daily", TODAY)
    buy_hint(session, player, view.game_id, TODAY)
    second = buy_hint(session, player, view.game_id, TODAY)
    third = buy_hint(session, player, view.game_id, TODAY)
    assert third == second and len(third.bought) == 2 and not third.can_buy_hint


def test_hints_do_nothing_on_a_finished_game(session, player):  # TC-028
    view = start_game(session, player, "daily", TODAY)
    submit_guess(session, player, view.game_id, DAILY_WORD, TODAY)
    out = buy_hint(session, player, view.game_id, TODAY)
    assert out.bought == [] and out.done and not out.can_buy_hint


def test_the_free_first_letter_shows_after_three_wrong_guesses(session, player):
    view = start_game(session, player, "daily", TODAY)
    out = None
    for g in wrong_words(DAILY_WORD, 3):
        out = submit_guess(session, player, view.game_id, g, TODAY)
    assert out.view.hint[0] == DAILY_WORD[0]


def test_paid_hints_cost_xp_but_never_below_zero(session, player):  # TC-029
    view = start_game(session, player, "practice", TODAY)
    word = game_row(session, view.game_id).word
    buy_hint(session, player, view.game_id, TODAY)
    buy_hint(session, player, view.game_id, TODAY)
    out = None
    for g in (*wrong_words(word, 5), word):
        out = submit_guess(session, player, view.game_id, g, TODAY)
    assert out.result.gained == 0  # 30 earned - 60 hint cost, floored
    assert out.result.hint_cost == 30  # what was actually taken off

    daily = start_game(session, player, "daily", TODAY)
    buy_hint(session, player, daily.game_id, TODAY)
    won = submit_guess(session, player, daily.game_id, DAILY_WORD, TODAY)
    assert won.result.gained == 60 + 100 + 10 - 30 and won.result.hint_cost == 30
    assert "no-hints" not in [b.id for b in won.result.unlocked]


# --- rollover
def test_an_unfinished_daily_from_yesterday_is_abandoned(session, player):  # TC-037
    old = start_game(session, player, "daily", TODAY)
    for g in wrong_words(DAILY_WORD, 2):
        submit_guess(session, player, old.game_id, g, TODAY)
    new = start_game(session, player, "daily", TODAY + 1)
    assert new.game_id != old.game_id and new.day == TODAY + 1 and new.rows == []
    assert game_row(session, old.game_id).status == "abandoned"
    p = session.get(Player, player.id)
    assert (p.xp, p.streak, p.played, p.wins, p.learned) == (0, 0, 0, 0, [])


def test_an_abandoned_game_cannot_be_played(session, player):  # TC-038
    old = start_game(session, player, "daily", TODAY)
    start_game(session, player, "daily", TODAY + 1)
    refused("unknown-puzzle", submit_guess, session, player, old.game_id, DAILY_WORD, TODAY + 1)
    refused("unknown-puzzle", buy_hint, session, player, old.game_id, TODAY + 1)


def test_a_stale_unfinished_daily_cannot_be_played_before_it_is_abandoned(session, player):
    old = start_game(session, player, "daily", TODAY)
    refused("unknown-puzzle", submit_guess, session, player, old.game_id, DAILY_WORD, TODAY + 1)
    assert game_row(session, old.game_id).status == "in_progress"
    assert game_row(session, old.game_id).guesses == []


def test_a_finished_daily_from_yesterday_stays_finished(session, player):
    old = start_game(session, player, "daily", TODAY)
    submit_guess(session, player, old.game_id, DAILY_WORD, TODAY)
    start_game(session, player, "daily", TODAY + 1)
    assert game_row(session, old.game_id).status == "won"


# --- concurrency (real Postgres row locks)
def _run_together(engine, n, work):
    barrier = Barrier(n)

    def call(i):
        with Session(engine) as s:
            barrier.wait()
            try:
                value = work(s, i)
                s.commit()
                return value
            except GameError as e:
                s.rollback()
                return e

    with ThreadPoolExecutor(n) as pool:
        return list(pool.map(call, range(n)))


def test_simultaneous_guesses_on_the_fifth_guess_accept_exactly_one(engine, session, player):  # TC-045
    view = start_game(session, player, "daily", TODAY)
    fresh = wrong_words(DAILY_WORD, 7)
    for g in fresh[:5]:
        submit_guess(session, player, view.game_id, g, TODAY)
    session.commit()

    def work(s, i):
        p = s.get(Player, player.id)
        return submit_guess(s, p, view.game_id, fresh[5 + i], TODAY)

    results = _run_together(engine, 2, work)
    assert sum(not isinstance(r, GameError) for r in results) == 1
    assert sum(isinstance(r, GameError) and r.code == "bad-request" for r in results) == 1
    with Session(engine) as s:
        assert len(s.get(Game, view.game_id).guesses) == MAX_GUESSES
        assert s.get(Player, player.id).played == 1  # settled once


def test_simultaneous_winning_guesses_credit_xp_once(engine, session, player):
    view = start_game(session, player, "daily", TODAY)
    session.commit()

    def work(s, i):
        return submit_guess(s, s.get(Player, player.id), view.game_id, DAILY_WORD, TODAY)

    results = _run_together(engine, 3, work)
    assert sum(not isinstance(r, GameError) for r in results) == 1
    with Session(engine) as s:
        p = s.get(Player, player.id)
        assert p.wins == 1 and p.xp == 60 + 100 + 10


def test_simultaneous_hint_purchases_stop_at_two_distinct_letters(engine, session, player):  # TC-046
    view = start_game(session, player, "daily", TODAY)
    session.commit()
    _run_together(engine, 5, lambda s, i: buy_hint(s, s.get(Player, player.id), view.game_id, TODAY))
    with Session(engine) as s:
        bought = s.get(Game, view.game_id).bought
        assert len(bought) == 2 and len(set(bought)) == 2


def test_simultaneous_daily_starts_make_one_game(engine, session, player):
    session.commit()
    results = _run_together(engine, 4, lambda s, i: start_game(s, s.get(Player, player.id), "daily", TODAY))
    assert len({r.game_id for r in results}) == 1
    with Session(engine) as s:
        assert s.scalar(select(func.count()).select_from(Game).where(Game.player_id == player.id)) == 1
