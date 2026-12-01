"""Players and the `me` view (TC-001, TC-003, TC-005, TC-006 at service level)."""
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select

from app.db.models import Game, LearnedWord, Player, User
from app.domain.progression import BADGES
from app.domain.words import TOTAL_WORDS, WORDS
from app.services.game_service import start_game, submit_guess
from app.domain.words import cluster_for_day
from app.services.player_service import DailyLimit, create_player_for_user, me_view
from tests.conftest import DEFAULT_NOW
from tests.services.conftest import DAILY_WORD, TODAY, make_player, wrong_words


def test_a_new_player_for_a_user_has_zeroed_stats(session):  # TC-001
    user = User(email="asha@example.com")
    session.add(user)
    session.flush()
    p = create_player_for_user(session, user)
    session.commit()
    assert p.user_id == user.id and user.player.id == p.id
    assert session.scalar(select(func.count()).select_from(Player)) == 1
    assert (p.xp, p.streak, p.best, p.played, p.wins, p.intro_seen) == (0, 0, 0, 0, 0, False)
    assert p.last_played_day is None and p.last_mode is None


def test_players_do_not_see_each_others_progress(session):
    a, b = make_player(session), make_player(session)
    start_game(session, a, "daily", TODAY)
    session.commit()
    assert session.scalar(select(func.count()).select_from(Game).where(Game.player_id == b.id)) == 0
    assert me_view(session, b, DEFAULT_NOW).has_saved_practice is False


def test_me_view_shape_for_a_new_player(session, player):
    me = me_view(session, player, DEFAULT_NOW)
    assert me.today == TODAY
    assert me.next_daily_at == datetime(2026, 12, 2, 18, 15, tzinfo=UTC)
    assert me.total == TOTAL_WORDS
    assert (me.stats.xp, me.stats.streak, me.stats.best, me.stats.learned, me.stats.badges) == (0, 0, 0, (), ())
    assert (me.level.level, me.level.next, me.level.progress) == (1, 200, 0)
    assert me.badge_catalog == BADGES
    assert me.last_mode is None and me.intro_seen is False
    assert me.has_saved_practice is False and me.resume_mode == "daily"


def test_a_stale_streak_shows_as_zero_but_best_is_kept(session, player):
    player.streak, player.best = 5, 5
    player.last_played_day = TODAY - 2
    assert me_view(session, player, DEFAULT_NOW).stats.streak == 0
    assert me_view(session, player, DEFAULT_NOW).stats.best == 5
    player.last_played_day = TODAY - 1
    assert me_view(session, player, DEFAULT_NOW).stats.streak == 5
    player.last_played_day = TODAY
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


RESETS = datetime(2026, 12, 2, 18, 15, tzinfo=UTC)  # the next Nepal midnight


def test_the_daily_limit_starts_empty_with_a_whole_cluster_to_go(session, player):  # TC-C22
    me = me_view(session, player, DEFAULT_NOW)
    assert me.daily_limit == DailyLimit(max=5, used=0, resets_at=RESETS, words_left_today=5)


def test_the_daily_limit_counts_started_games_and_unlearned_words(session, player):  # TC-C22
    daily = start_game(session, player, "daily", TODAY)
    assert me_view(session, player, DEFAULT_NOW).daily_limit == DailyLimit(5, 1, RESETS, 5)  # started, nothing learned yet
    submit_guess(session, player, daily.game_id, DAILY_WORD, TODAY)
    assert me_view(session, player, DEFAULT_NOW).daily_limit == DailyLimit(5, 1, RESETS, 4)
    practice = start_game(session, player, "practice", TODAY)
    submit_guess(session, player, practice.game_id, session.get(Game, practice.game_id).word, TODAY)
    assert me_view(session, player, DEFAULT_NOW).daily_limit == DailyLimit(5, 2, RESETS, 3)


def test_the_daily_limit_for_a_day_with_no_cluster_has_no_words_left(session, player):  # TC-C22
    from app.domain.words import CLUSTERS

    after = DEFAULT_NOW + timedelta(days=len(CLUSTERS))
    me = me_view(session, player, after)
    assert cluster_for_day(me.today) is None
    assert (me.daily_limit.used, me.daily_limit.words_left_today) == (0, 0)


def test_a_new_day_starts_the_count_again(session, player):  # TC-C22, TC-C23
    start_game(session, player, "daily", TODAY)
    tomorrow = me_view(session, player, DEFAULT_NOW + timedelta(days=1))
    assert tomorrow.daily_limit.used == 0 and tomorrow.daily_limit.words_left_today == 5
    assert tomorrow.daily_limit.resets_at == RESETS + timedelta(days=1)
