"""Schema and constraints (TC-060 migration part, plus the data-model rules from the PRD)."""
import uuid

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models import Base, Game, LearnedWord, Player, PlayerBadge
from tests.conftest import alembic_config

TABLES = {"players", "learned_words", "player_badges", "games"}


def tables(engine) -> set[str]:
    return set(inspect(engine).get_table_names()) - {"alembic_version"}


def test_upgrade_downgrade_upgrade_round_trip(engine):
    cfg = alembic_config()
    assert tables(engine) == TABLES
    command.downgrade(cfg, "base")
    try:
        assert tables(engine) == set()
        command.upgrade(cfg, "head")
        assert tables(engine) == TABLES
    finally:
        command.upgrade(cfg, "head")  # leave the shared test database migrated for the other tests


def test_models_and_migration_agree(engine):
    with engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    assert diff == []


@pytest.fixture
def session(engine):
    with Session(engine) as s:
        yield s


def new_player(session) -> Player:
    p = Player(id=uuid.uuid4())
    session.add(p)
    session.flush()
    return p


def test_new_player_has_zeroed_stats(session):
    p = new_player(session)
    session.commit()
    session.refresh(p)
    assert (p.xp, p.streak, p.best, p.played, p.wins, p.intro_seen) == (0, 0, 0, 0, 0, False)
    assert p.last_win_day is None and p.last_mode is None and p.created_at is not None


def test_learned_words_and_badges_are_unique_per_player_and_keep_order(session):
    p = new_player(session)
    session.add_all([LearnedWord(player_id=p.id, word=w) for w in ("merit", "adapt", "grant")])
    session.add_all([PlayerBadge(player_id=p.id, badge_id=b) for b in ("first-word", "sharp-eye")])
    session.commit()
    session.refresh(p)
    assert [w.word for w in p.learned] == ["merit", "adapt", "grant"]
    assert [b.badge_id for b in p.badges] == ["first-word", "sharp-eye"]
    session.add(LearnedWord(player_id=p.id, word="merit"))
    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()
    p2 = new_player(session)
    session.add(LearnedWord(player_id=p2.id, word="merit"))  # another player may learn the same word
    session.commit()


def daily(player, day=100, **kw) -> Game:
    return Game(player_id=player.id, mode="daily", day=day, word="merit", **kw)


def practice(player, **kw) -> Game:
    return Game(player_id=player.id, mode="practice", word="grant", **kw)


def test_game_defaults_are_empty_and_in_progress(session):
    p = new_player(session)
    g = daily(p)
    session.add(g)
    session.commit()
    session.refresh(g)
    assert (g.guesses, g.bought, g.status, g.won) == ([], [], "in_progress", False)


def test_one_daily_game_per_player_per_day(session):
    p = new_player(session)
    session.add(daily(p, day=100))
    session.flush()
    session.add(daily(p, day=100))
    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()


def test_daily_rows_for_other_days_or_players_are_fine(session):
    p, q = new_player(session), new_player(session)
    session.add_all([daily(p, day=100), daily(p, day=101), daily(q, day=100)])
    session.commit()


def test_only_one_active_practice_game_per_player(session):
    p = new_player(session)
    session.add(practice(p))
    session.flush()
    session.add(practice(p))
    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()


def test_a_finished_practice_game_does_not_block_a_new_one(session):
    p = new_player(session)
    session.add(practice(p, status="won", won=True))
    session.add(practice(p, status="lost"))
    session.add(practice(p))
    session.commit()


@pytest.mark.parametrize(
    "kwargs",
    [
        {"mode": "weekly", "day": 1},  # unknown mode
        {"mode": "daily", "day": None},  # daily needs a day
        {"mode": "practice", "day": 5},  # practice has no day
        {"mode": "daily", "day": 1, "status": "paused"},  # unknown status
    ],
)
def test_game_check_constraints(session, kwargs):
    p = new_player(session)
    session.add(Game(player_id=p.id, word="merit", **kwargs))
    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()


def test_player_last_mode_is_checked(session):
    session.add(Player(id=uuid.uuid4(), last_mode="sideways"))
    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()


def test_deleting_a_player_removes_their_rows(session, engine):
    p = new_player(session)
    session.add_all([LearnedWord(player_id=p.id, word="merit"), PlayerBadge(player_id=p.id, badge_id="x"), daily(p)])
    session.commit()
    session.execute(text("DELETE FROM players WHERE id = :id"), {"id": p.id})
    session.commit()
    for t in ("learned_words", "player_badges", "games"):
        assert session.execute(text(f"SELECT count(*) FROM {t}")).scalar() == 0
