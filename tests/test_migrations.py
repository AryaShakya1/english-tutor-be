"""Schema and constraints (TC-060 migration part, plus the data-model rules from the PRD; TC-A53, A54, A55)."""
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models import AuthIdentity, Base, Game, LearnedWord, Player, PlayerBadge, RefreshToken, User
from tests.conftest import alembic_config

GAME_TABLES = {"players", "learned_words", "player_badges", "games"}
AUTH_TABLES = {"users", "auth_identities", "refresh_tokens", "auth_attempts"}
TABLES = GAME_TABLES | AUTH_TABLES


def tables(engine) -> set[str]:
    return set(inspect(engine).get_table_names()) - {"alembic_version"}


def columns(engine, table: str) -> set[str]:
    return {c["name"] for c in inspect(engine).get_columns(table)}


def test_upgrade_downgrade_upgrade_round_trip(engine):  # TC-A54
    cfg = alembic_config()
    assert tables(engine) == TABLES
    command.downgrade(cfg, "base")
    try:
        assert tables(engine) == set()
        command.upgrade(cfg, "head")
        assert tables(engine) == TABLES
    finally:
        command.upgrade(cfg, "head")  # leave the shared test database migrated for the other tests


def test_downgrading_0002_removes_the_auth_tables_and_player_user_id(engine):  # TC-A54
    cfg = alembic_config()
    command.downgrade(cfg, "0001")
    try:
        assert tables(engine) == GAME_TABLES
        assert "user_id" not in columns(engine, "players")
    finally:
        command.upgrade(cfg, "head")
    assert tables(engine) == TABLES and "user_id" in columns(engine, "players")


def picture_column(engine):
    return next((c for c in inspect(engine).get_columns("users") if c["name"] == "picture"), None)


def test_0003_adds_a_nullable_picture_and_keeps_every_existing_user(engine):  # TC-S04
    cfg = alembic_config()
    user_id, player_id = uuid.uuid4(), uuid.uuid4()
    command.downgrade(cfg, "0002")
    try:
        assert picture_column(engine) is None  # the schema as it was before pictures
        with engine.begin() as conn:
            conn.execute(text("INSERT INTO users (id, email) VALUES (:id, 'old@example.com')"), {"id": user_id})
            conn.execute(text("INSERT INTO players (id, user_id) VALUES (:p, :u)"), {"p": player_id, "u": user_id})
    finally:
        command.upgrade(cfg, "head")  # the migration under test; also leaves the shared test database migrated
    column = picture_column(engine)
    assert column is not None and column["nullable"] is True and column["default"] is None
    assert column["type"].length == 2048
    with engine.connect() as conn:
        assert conn.execute(text("SELECT email, picture FROM users WHERE id = :id"), {"id": user_id}).one() == ("old@example.com", None)
        assert conn.execute(text("SELECT count(*) FROM players WHERE id = :id"), {"id": player_id}).scalar() == 1


def test_downgrading_0003_drops_the_picture_and_nothing_else(engine):  # TC-S05
    cfg = alembic_config()
    command.downgrade(cfg, "-1")
    try:
        assert picture_column(engine) is None
        assert tables(engine) == TABLES  # every table is still there
    finally:
        command.upgrade(cfg, "head")
    assert picture_column(engine) is not None


def test_0002_clears_anonymous_players_and_adds_the_auth_tables(engine):  # TC-A53
    cfg = alembic_config()
    pid, gid = uuid.uuid4(), uuid.uuid4()
    command.downgrade(cfg, "0001")
    try:
        with engine.begin() as conn:  # the schema as it was before accounts: players have no owner
            conn.execute(text("INSERT INTO players (id) VALUES (:id)"), {"id": pid})
            conn.execute(
                text("INSERT INTO games (id, player_id, mode, day, word) VALUES (:g, :p, 'daily', 1, 'merit')"),
                {"g": gid, "p": pid},
            )
            conn.execute(text("INSERT INTO learned_words (player_id, word) VALUES (:p, 'merit')"), {"p": pid})
            conn.execute(text("INSERT INTO player_badges (player_id, badge_id) VALUES (:p, 'first-word')"), {"p": pid})
    finally:
        command.upgrade(cfg, "head")  # the migration under test; also leaves the shared test database migrated
    with engine.connect() as conn:
        for t in ("players", "games", "learned_words", "player_badges", "users", "auth_identities", "refresh_tokens"):
            assert conn.execute(text(f"SELECT count(*) FROM {t}")).scalar() == 0, t
    assert AUTH_TABLES <= tables(engine)
    user_id = next(c for c in inspect(engine).get_columns("players") if c["name"] == "user_id")
    assert user_id["nullable"] is False
    uniques = [set(u["column_names"]) for u in inspect(engine).get_unique_constraints("players")]
    assert {"user_id"} in uniques


def test_models_and_migration_agree(engine):
    with engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    assert diff == []


@pytest.fixture
def session(engine):
    with Session(engine) as s:
        yield s


def new_user(session, email: str | None = None) -> User:
    u = User(email=email or f"{uuid.uuid4().hex}@example.com")
    session.add(u)
    session.flush()
    return u


def new_player(session) -> Player:
    p = Player(id=uuid.uuid4(), user_id=new_user(session).id)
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
    session.add(Player(id=uuid.uuid4(), user_id=new_user(session).id, last_mode="sideways"))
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


# ---------------------------------------------------------------- accounts (TC-A55)


def test_a_user_has_one_player(session):  # TC-A55
    u = new_user(session)
    session.add(Player(id=uuid.uuid4(), user_id=u.id))
    session.flush()
    session.add(Player(id=uuid.uuid4(), user_id=u.id))
    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()


def test_a_player_needs_a_user(session):  # TC-A55
    session.add(Player(id=uuid.uuid4(), user_id=uuid.uuid4()))  # no such user
    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()


def test_emails_are_unique(session):  # TC-A55
    new_user(session, "a@example.com")
    session.add(User(email="a@example.com"))
    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()


def test_a_new_user_gets_the_documented_defaults(session):  # TC-A55
    u = new_user(session)
    session.commit()
    session.refresh(u)
    assert (u.role, u.email_verified, u.password_hash, u.name) == ("user", False, None, None)
    assert u.created_at is not None


def test_an_identity_belongs_to_one_user_and_one_provider_account(session):  # TC-A55
    a, b = new_user(session), new_user(session)
    session.add(AuthIdentity(user_id=a.id, provider="google", provider_user_id="g-1"))
    session.flush()
    session.add(AuthIdentity(user_id=b.id, provider="google", provider_user_id="g-1"))  # same Google account
    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()


def test_the_same_provider_id_under_another_provider_is_fine(session):  # TC-A55
    a = new_user(session)
    session.add_all(
        [
            AuthIdentity(user_id=a.id, provider="google", provider_user_id="x"),
            AuthIdentity(user_id=a.id, provider="password", provider_user_id="x"),
        ]
    )
    session.commit()


def test_an_identity_provider_is_checked(session):  # TC-A55
    a = new_user(session)
    session.add(AuthIdentity(user_id=a.id, provider="myspace", provider_user_id="x"))
    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()


def refresh(user, token_hash: str, family=None) -> RefreshToken:
    return RefreshToken(
        user_id=user.id,
        family_id=family or uuid.uuid4(),
        token_hash=token_hash,
        expires_at=datetime.now(UTC) + timedelta(days=30),
    )


def test_refresh_token_hashes_are_unique(session):  # TC-A55
    u = new_user(session)
    session.add(refresh(u, "a" * 64))
    session.flush()
    session.add(refresh(u, "a" * 64))
    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()


def test_deleting_a_user_removes_everything_that_belongs_to_them(session, engine):  # TC-A55
    u = new_user(session)
    p = Player(id=uuid.uuid4(), user_id=u.id)
    session.add(p)
    session.flush()
    session.add_all(
        [
            LearnedWord(player_id=p.id, word="merit"),
            PlayerBadge(player_id=p.id, badge_id="first-word"),
            daily(p),
            AuthIdentity(user_id=u.id, provider="password", provider_user_id=str(u.id)),
            refresh(u, "b" * 64),
        ]
    )
    session.commit()
    other = new_player(session)  # someone else, who must be left alone
    session.commit()
    session.execute(text("DELETE FROM users WHERE id = :id"), {"id": u.id})
    session.commit()
    for t in ("players", "learned_words", "player_badges", "games", "auth_identities", "refresh_tokens"):
        expected = 1 if t == "players" else 0
        assert session.execute(text(f"SELECT count(*) FROM {t}")).scalar() == expected, t
    assert session.get(Player, other.id) is not None
