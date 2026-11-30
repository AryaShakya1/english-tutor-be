"""Players and the `me` view (TC-001, TC-003, TC-005, TC-006 at service level)."""
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import Game, LearnedWord, Player
from app.domain.progression import BADGES
from app.domain.words import TOTAL_WORDS, WORDS
from app.services.game_service import start_game, submit_guess
from app.services.player_service import get_or_create_player, me_view
from tests.conftest import DEFAULT_NOW
from tests.services.conftest import DAILY_WORD, TODAY, wrong_words


def test_a_new_player_is_created_once_with_zeroed_stats(session):
    pid = uuid.uuid4()
    a = get_or_create_player(session, pid)
    b = get_or_create_player(session, pid)
    session.commit()
    assert a.id == b.id == pid
    assert session.scalar(select(func.count()).select_from(Player)) == 1
    assert (a.xp, a.streak, a.best, a.played, a.wins, a.intro_seen) == (0, 0, 0, 0, 0, False)


def test_two_first_calls_at_once_still_make_one_player(engine):
    from concurrent.futures import ThreadPoolExecutor

    pid = uuid.uuid4()

    def first_call(_):
        with Session(engine) as s:
            get_or_create_player(s, pid)
            s.commit()

    with ThreadPoolExecutor(4) as pool:
        list(pool.map(first_call, range(4)))
    with Session(engine) as s:
        assert s.scalar(select(func.count()).select_from(Player)) == 1


def test_players_do_not_see_each_others_progress(session):
    a = get_or_create_player(session, uuid.uuid4())
    b = get_or_create_player(session, uuid.uuid4())
    start_game(session, a, "daily", TODAY)
    session.commit()
    assert session.scalar(select(func.count()).select_from(Game).where(Game.player_id == b.id)) == 0
    assert me_view(session, b, DEFAULT_NOW).has_saved_practice is False


def test_me_view_shape_for_a_new_player(session, player):
    me = me_view(session, player, DEFAULT_NOW)
    assert me.today == TODAY
    assert me.next_daily_at == datetime(2026, 11, 24, 18, 15, tzinfo=UTC)
    assert me.total == TOTAL_WORDS
    assert (me.stats.xp, me.stats.streak, me.stats.best, me.stats.learned, me.stats.badges) == (0, 0, 0, (), ())
    assert (me.level.level, me.level.next, me.level.progress) == (1, 200, 0)
    assert me.badge_catalog == BADGES
    assert me.last_mode is None and me.intro_seen is False
    assert me.has_saved_practice is False and me.resume_mode == "daily"


def test_a_stale_streak_shows_as_zero_but_best_is_kept(session, player):
    player.streak, player.best = 5, 5
    player.last_win_day = TODAY - 2
    assert me_view(session, player, DEFAULT_NOW).stats.streak == 0
    assert me_view(session, player, DEFAULT_NOW).stats.best == 5
    player.last_win_day = TODAY - 1
    assert me_view(session, player, DEFAULT_NOW).stats.streak == 5
    player.last_win_day = TODAY
    assert me_view(session, player, DEFAULT_NOW).stats.streak == 5


def test_me_reports_an_unfinished_practice_game_until_it_ends(session, player):
    view = start_game(session, player, "practice", TODAY)
    assert me_view(session, player, DEFAULT_NOW).has_saved_practice is True
    game = session.get(Game, view.game_id)
    for guess in wrong_words(game.word, 5):
        submit_guess(session, player, view.game_id, guess, TODAY)
    assert me_view(session, player, DEFAULT_NOW).has_saved_practice is True
    submit_guess(session, player, view.game_id, game.word, TODAY)
    me = me_view(session, player, DEFAULT_NOW)
    assert me.has_saved_practice is False and me.intro_seen is True


def test_resume_mode_is_practice_only_when_chosen_last_daily_is_done_and_practice_is_unfinished(session, player):
    start_game(session, player, "daily", TODAY)
    start_game(session, player, "practice", TODAY)  # last_mode = practice, daily unfinished
    assert me_view(session, player, DEFAULT_NOW).resume_mode == "daily"
    daily = session.scalar(select(Game).where(Game.player_id == player.id, Game.mode == "daily"))
    for guess in (*wrong_words(daily.word, 5), daily.word):
        submit_guess(session, player, daily.id, guess, TODAY)
    assert me_view(session, player, DEFAULT_NOW).resume_mode == "practice"
    start_game(session, player, "daily", TODAY)  # "Back to today"
    assert me_view(session, player, DEFAULT_NOW).resume_mode == "daily"


def test_next_day_the_daily_is_open_again(session, player):
    daily = start_game(session, player, "daily", TODAY)
    for guess in (*wrong_words(DAILY_WORD, 5), DAILY_WORD):
        submit_guess(session, player, daily.game_id, guess, TODAY)
    tomorrow = DEFAULT_NOW + timedelta(days=1)
    me = me_view(session, player, tomorrow)
    assert me.today == TODAY + 1 and me.stats.streak == 1 and me.resume_mode == "daily"
    assert session.scalar(select(func.count()).select_from(LearnedWord)) == 1
