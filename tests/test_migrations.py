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
TEAM_TABLES = {"teams", "team_members", "team_invites"}
EVENT_TABLES = {"game_events"}
TEAM_EVENT_TABLES = {"team_events"}
VERIFY_TABLES = {"email_verifications"}
CROSSWORD_TABLES = {"crossword_runs"}
WORKOUT_TABLES = {"workout_runs", "word_reviews"}  # 0014 only: 0015 drops them again
WORLD_TABLES = {"world_known", "world_rounds"}
WHERE_TABLES = {"where_runs"}
HUNT_TABLES = {"hunt_runs"}
TABLES = GAME_TABLES | AUTH_TABLES | TEAM_TABLES | EVENT_TABLES | CROSSWORD_TABLES | TEAM_EVENT_TABLES | VERIFY_TABLES | WORLD_TABLES | WHERE_TABLES | HUNT_TABLES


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


def test_0005_adds_teams_and_keeps_every_existing_user_and_game(engine):  # TC-A04
    cfg = alembic_config()
    user_id, player_id = uuid.uuid4(), uuid.uuid4()
    command.downgrade(cfg, "0004")
    try:
        assert tables(engine) == TABLES - HUNT_TABLES - WHERE_TABLES - WORLD_TABLES - VERIFY_TABLES - TEAM_TABLES - EVENT_TABLES - CROSSWORD_TABLES - TEAM_EVENT_TABLES - TEAM_EVENT_TABLES
        assert not {"last_login_at", "solo_chosen"} & columns(engine, "users") and "finished_at" not in columns(engine, "games")
        with engine.begin() as conn:
            conn.execute(text("INSERT INTO users (id, email) VALUES (:id, 'old@example.com')"), {"id": user_id})
            conn.execute(text("INSERT INTO players (id, user_id) VALUES (:p, :u)"), {"p": player_id, "u": user_id})
            conn.execute(
                text("INSERT INTO games (id, player_id, mode, day, word, status, won) VALUES (:g, :p, 'daily', 20000, 'merit', 'won', true)"),
                {"g": uuid.uuid4(), "p": player_id},
            )
    finally:
        command.upgrade(cfg, "head")
    assert tables(engine) == TABLES
    with engine.connect() as conn:
        row = conn.execute(text("SELECT last_login_at, solo_chosen, role FROM users")).one()
        assert (row.last_login_at, row.solo_chosen, row.role) == (None, False, "user")
        assert conn.execute(text("SELECT finished_at FROM games")).scalar() is None  # old games are not backfilled
        assert conn.execute(text("SELECT count(*) FROM games")).scalar() == 1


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
    command.downgrade(cfg, "0002")
    try:
        assert picture_column(engine) is None
        assert tables(engine) == TABLES - HUNT_TABLES - WHERE_TABLES - WORLD_TABLES - VERIFY_TABLES - TEAM_TABLES - EVENT_TABLES - CROSSWORD_TABLES - TEAM_EVENT_TABLES - TEAM_EVENT_TABLES  # every table from before teams is still there
    finally:
        command.upgrade(cfg, "head")
    assert picture_column(engine) is not None


def index_names(engine, table: str) -> set[str]:
    return {i["name"] for i in inspect(engine).get_indexes(table)}


def test_0004_backfills_learned_at_started_day_and_last_played_day_and_keeps_progress(engine):  # TC-C37
    cfg = alembic_config()
    user_id, player_id = uuid.uuid4(), uuid.uuid4()
    won_game, open_game = uuid.uuid4(), uuid.uuid4()
    started = datetime(2026, 11, 30, 18, 30, tzinfo=UTC)  # 00:15 on 1 December in Nepal, day number 20788
    command.downgrade(cfg, "0003")
    try:
        assert {"learned_at"} & columns(engine, "learned_words") == set()  # the schema as it was before
        assert "started_day" not in columns(engine, "games") and "last_win_day" in columns(engine, "players")
        with engine.begin() as conn:
            conn.execute(text("INSERT INTO users (id, email) VALUES (:id, 'old@example.com')"), {"id": user_id})
            conn.execute(
                text("INSERT INTO players (id, user_id, streak, best, last_win_day) VALUES (:p, :u, 4, 7, 20000)"),
                {"p": player_id, "u": user_id},
            )
            conn.execute(
                text("INSERT INTO games (id, player_id, mode, day, word, status, won, created_at) VALUES (:g, :p, 'daily', 20788, 'merit', 'won', true, :t)"),
                {"g": won_game, "p": player_id, "t": started},
            )
            conn.execute(
                text("INSERT INTO games (id, player_id, mode, day, word, status, created_at) VALUES (:g, :p, 'daily', 20787, 'grant', 'in_progress', :t)"),
                {"g": open_game, "p": player_id, "t": started - timedelta(days=1, hours=9)},
            )
            conn.execute(text("INSERT INTO learned_words (player_id, word) VALUES (:p, 'merit'), (:p, 'adapt')"), {"p": player_id})
    finally:
        command.upgrade(cfg, "head")  # the migration under test; also leaves the shared test database migrated
    assert "last_win_day" not in columns(engine, "players") and "last_played_day" in columns(engine, "players")
    assert {"learned_at"} <= columns(engine, "learned_words") and {"started_day", "cluster_id"} <= columns(engine, "games")
    assert "ix_games_player_started_day" in index_names(engine, "games")
    with engine.connect() as conn:
        learned = dict(conn.execute(text("SELECT word, learned_at FROM learned_words WHERE player_id = :p"), {"p": player_id}).all())
        assert learned["merit"] == started  # from the player's finished game for that word
        assert abs((learned["adapt"] - datetime.now(UTC)).total_seconds()) < 120  # no game: the time of the migration
        days = dict(conn.execute(text("SELECT id, started_day FROM games WHERE player_id = :p"), {"p": player_id}).all())
        assert days[won_game] == 20788  # 18:30 UTC is already the next day in Nepal
        assert days[open_game] == 20786  # 09:30 UTC on 29 November is 15:15 in Nepal: still the 29th
        assert conn.execute(text("SELECT cluster_id FROM games WHERE id = :g"), {"g": won_game}).scalar() is None
        row = conn.execute(text("SELECT streak, best, last_played_day FROM players WHERE id = :p"), {"p": player_id}).one()
        assert tuple(row) == (4, 7, 20000)  # the streak and best streak are kept; last_win_day became last_played_day
        nullable = {c["name"]: c["nullable"] for c in inspect(engine).get_columns("learned_words")}
        assert nullable["learned_at"] is False
        assert {c["name"]: c["nullable"] for c in inspect(engine).get_columns("games")}["started_day"] is False


def test_new_rows_get_a_learned_at_and_a_started_day_by_default(session):  # TC-C37
    p = new_player(session)
    session.add(LearnedWord(player_id=p.id, word="merit"))
    g = Game(player_id=p.id, mode="practice", word="grant")
    session.add(g)
    session.commit()
    session.refresh(g)
    learned = session.query(LearnedWord).filter_by(player_id=p.id).one()
    assert learned.learned_at is not None
    nepal_today = int((datetime.now(UTC) + timedelta(hours=5, minutes=45)).timestamp() // 86400)
    assert g.started_day in (nepal_today, nepal_today - 1)  # equal unless midnight passed between the two reads


def test_downgrading_0004_restores_last_win_day_and_drops_the_new_columns(engine):  # TC-C37
    cfg = alembic_config()
    user_id, player_id = uuid.uuid4(), uuid.uuid4()
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO users (id, email) VALUES (:id, 'down@example.com')"), {"id": user_id})
        conn.execute(text("INSERT INTO players (id, user_id, streak, best, last_played_day) VALUES (:p, :u, 3, 3, 77)"), {"p": player_id, "u": user_id})
    command.downgrade(cfg, "0003")
    try:
        assert "last_win_day" in columns(engine, "players") and "last_played_day" not in columns(engine, "players")
        assert "learned_at" not in columns(engine, "learned_words")
        assert not {"started_day", "cluster_id"} & columns(engine, "games")
        assert "ix_games_player_started_day" not in index_names(engine, "games")
        with engine.connect() as conn:
            assert tuple(conn.execute(text("SELECT streak, best, last_win_day FROM players WHERE id = :p"), {"p": player_id}).one()) == (3, 3, 77)
    finally:
        command.upgrade(cfg, "head")
    assert "last_played_day" in columns(engine, "players")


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
    assert p.last_played_day is None and p.last_mode is None and p.created_at is not None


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


def test_0006_adds_game_events_and_downgrade_removes_only_them(engine):  # TC-001
    cfg = alembic_config()
    assert columns(engine, "game_events") == {"id", "game_id", "kind", "value", "created_at"}
    assert any(i["column_names"] == ["game_id", "created_at"] for i in inspect(engine).get_indexes("game_events"))
    command.downgrade(cfg, "0005")
    try:
        assert tables(engine) == TABLES - HUNT_TABLES - WHERE_TABLES - WORLD_TABLES - VERIFY_TABLES - EVENT_TABLES - CROSSWORD_TABLES - TEAM_EVENT_TABLES
    finally:
        command.upgrade(cfg, "head")
    assert "game_events" in tables(engine)


# ---------------------------------------------------------------- 0007: email invites (TC-065)


def _seed_team(conn) -> tuple[uuid.UUID, uuid.UUID]:
    user_id, team_id = uuid.uuid4(), uuid.uuid4()
    conn.execute(text("INSERT INTO users (id, email) VALUES (:id, :email)"), {"id": user_id, "email": f"{user_id.hex}@example.com"})
    conn.execute(
        text("INSERT INTO teams (id, name, name_key, created_by) VALUES (:t, 'Wizards', :key, :u)"),
        {"t": team_id, "key": f"wizards-{team_id.hex}", "u": user_id},
    )
    return user_id, team_id


def _insert_invite(conn, team_id, user_id, *, kind=None, email=None, used=False, revoked=False) -> None:
    columns = "id, team_id, created_by, token_hash, expires_at, used_at, revoked_at" + (", kind, email" if kind else "")
    values = ":id, :t, :u, :h, now() + interval '3 days', " + ("now()" if used else "NULL") + ", " + ("now()" if revoked else "NULL")
    params = {"id": uuid.uuid4(), "t": team_id, "u": user_id, "h": uuid.uuid4().hex + uuid.uuid4().hex}
    if kind:
        values += ", :kind, :email"
        params |= {"kind": kind, "email": email}
    conn.execute(text(f"INSERT INTO team_invites ({columns}) VALUES ({values})"), params)


def test_0007_turns_every_existing_invite_into_a_code(engine):  # TC-065
    cfg = alembic_config()
    command.downgrade(cfg, "0006")
    try:
        assert not {"kind", "email"} & columns(engine, "team_invites")
        with engine.begin() as conn:
            user_id, team_id = _seed_team(conn)
            _insert_invite(conn, team_id, user_id)
    finally:
        command.upgrade(cfg, "head")
    assert {"kind", "email"} <= columns(engine, "team_invites")
    with engine.connect() as conn:
        row = conn.execute(text("SELECT kind, email FROM team_invites")).one()
    assert (row.kind, row.email) == ("code", None)


def test_0007_downgrade_drops_email_invites_but_keeps_codes(engine):  # TC-065
    cfg = alembic_config()
    with engine.begin() as conn:
        user_id, team_id = _seed_team(conn)
        _insert_invite(conn, team_id, user_id)
        _insert_invite(conn, team_id, user_id, kind="email", email="sam@example.com")
    command.downgrade(cfg, "0006")
    try:
        with engine.connect() as conn:
            assert conn.execute(text("SELECT count(*) FROM team_invites")).scalar() == 1
    finally:
        command.upgrade(cfg, "head")


def test_only_one_live_email_invite_per_team_and_address(engine):  # TC-065
    with engine.begin() as conn:
        user_id, team_id = _seed_team(conn)
        _, other_team = _seed_team(conn)
        _insert_invite(conn, team_id, user_id, kind="email", email="sam@example.com")
        _insert_invite(conn, other_team, user_id, kind="email", email="sam@example.com")  # another team: fine
        _insert_invite(conn, team_id, user_id, kind="email", email="lee@example.com")  # another address: fine
        _insert_invite(conn, team_id, user_id)  # codes have no address and never collide
        _insert_invite(conn, team_id, user_id)
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            _insert_invite(conn, team_id, user_id, kind="email", email="sam@example.com")


def test_a_used_or_revoked_email_invite_does_not_block_a_new_one(engine):  # TC-065
    with engine.begin() as conn:
        user_id, team_id = _seed_team(conn)
        _insert_invite(conn, team_id, user_id, kind="email", email="sam@example.com", used=True)
        _insert_invite(conn, team_id, user_id, kind="email", email="sam@example.com", revoked=True)
        _insert_invite(conn, team_id, user_id, kind="email", email="sam@example.com")
        count = conn.execute(text("SELECT count(*) FROM team_invites WHERE email = 'sam@example.com'")).scalar()
    assert count == 3


def test_0008_adds_crossword_runs_with_one_run_per_player_per_day(engine):  # TC-049
    cfg = alembic_config()
    user_id, player_id = uuid.uuid4(), uuid.uuid4()
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO users (id, email) VALUES (:id, 'cw@example.com')"), {"id": user_id})
        conn.execute(text("INSERT INTO players (id, user_id) VALUES (:p, :u)"), {"p": player_id, "u": user_id})
    insert = text("INSERT INTO crossword_runs (id, player_id, day, letters) VALUES (:id, :p, :d, :l)")
    letters = "." * 25
    with engine.begin() as conn:
        conn.execute(insert, {"id": uuid.uuid4(), "p": player_id, "d": 20000, "l": letters})
        row = conn.execute(text("SELECT hints_used, status, solved_at FROM crossword_runs")).one()
    assert tuple(row) == (0, "in_progress", None)
    with pytest.raises(IntegrityError):  # one run per player per day
        with engine.begin() as conn:
            conn.execute(insert, {"id": uuid.uuid4(), "p": player_id, "d": 20000, "l": letters})
    with engine.begin() as conn:  # another day is fine
        conn.execute(insert, {"id": uuid.uuid4(), "p": player_id, "d": 20001, "l": letters})
    with pytest.raises(IntegrityError):  # only the three known statuses
        with engine.begin() as conn:
            conn.execute(text("UPDATE crossword_runs SET status = 'cheated'"))
    with engine.begin() as conn:  # deleting the player removes their runs
        conn.execute(text("DELETE FROM players WHERE id = :p"), {"p": player_id})
        assert conn.execute(text("SELECT count(*) FROM crossword_runs")).scalar() == 0
    command.downgrade(cfg, "0007")
    try:
        assert tables(engine) == TABLES - HUNT_TABLES - WHERE_TABLES - WORLD_TABLES - VERIFY_TABLES - CROSSWORD_TABLES - TEAM_EVENT_TABLES
    finally:
        command.upgrade(cfg, "head")
    assert tables(engine) == TABLES


def test_0009_adds_team_events_and_downgrades_cleanly(engine):  # TC-001
    cfg = alembic_config()
    command.downgrade(cfg, "0008")
    try:
        assert tables(engine) == TABLES - HUNT_TABLES - WHERE_TABLES - WORLD_TABLES - VERIFY_TABLES - TEAM_EVENT_TABLES
        command.upgrade(cfg, "head")
        assert tables(engine) == TABLES
        assert columns(engine, "team_events") == {"id", "team_id", "user_id", "kind", "detail", "ref", "created_at"}
    finally:
        command.upgrade(cfg, "head")


def test_0011_adds_email_verifications_with_a_unique_hash_that_goes_with_the_user(engine):  # TC-039
    cfg = alembic_config()
    user_id = uuid.uuid4()
    assert "email_verifications" in tables(engine)
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO users (id, email) VALUES (:id, 'v@example.com')"), {"id": user_id})
        conn.execute(
            text("INSERT INTO email_verifications (id, user_id, token_hash, expires_at) VALUES (:i, :u, 'h1', now())"),
            {"i": uuid.uuid4(), "u": user_id},
        )
    with pytest.raises(IntegrityError), engine.begin() as conn:  # the hash is unique
        conn.execute(
            text("INSERT INTO email_verifications (id, user_id, token_hash, expires_at) VALUES (:i, :u, 'h1', now())"),
            {"i": uuid.uuid4(), "u": user_id},
        )
    with engine.begin() as conn:  # deleting the user deletes its links
        conn.execute(text("DELETE FROM users WHERE id = :id"), {"id": user_id})
        assert conn.execute(text("SELECT count(*) FROM email_verifications")).scalar() == 0
    command.downgrade(cfg, "0010")
    try:
        assert "email_verifications" not in tables(engine)
    finally:
        command.upgrade(cfg, "head")
    assert "email_verifications" in tables(engine)


def test_0013_adds_the_two_nullable_terms_columns_and_downgrade_drops_them(engine):  # TC-B5
    assert {"terms_accepted_at", "terms_version"} <= columns(engine, "users")
    cfg = alembic_config()
    command.downgrade(cfg, "0012")
    assert not {"terms_accepted_at", "terms_version"} & columns(engine, "users")
    command.upgrade(cfg, "head")


def test_0015_swaps_the_brain_workout_for_the_world_explorer_and_keeps_learned_words(engine):
    cfg = alembic_config()
    player = uuid.uuid4()
    command.downgrade(cfg, "0014")
    try:
        assert tables(engine) == TABLES - HUNT_TABLES - WHERE_TABLES - WORLD_TABLES | WORKOUT_TABLES
        with engine.begin() as conn:
            conn.execute(text("INSERT INTO users (id, email) VALUES (:id, 'map@example.com')"), {"id": player})
            conn.execute(text("INSERT INTO players (id, user_id) VALUES (:id, :id)"), {"id": player})
            conn.execute(text("INSERT INTO learned_words (player_id, word) VALUES (:id, 'adapt')"), {"id": player})
            conn.execute(text("INSERT INTO word_reviews (player_id, word, due_day) VALUES (:id, 'adapt', 1)"), {"id": player})
    finally:
        command.upgrade(cfg, "head")
    assert tables(engine) == TABLES
    with engine.connect() as conn:
        assert conn.execute(text("SELECT word FROM learned_words WHERE player_id = :id"), {"id": player}).scalars().all() == ["adapt"]


def test_0018_adds_wrong_searches_and_removes_only_unfinished_hunts_without_a_trail(engine):
    cfg = alembic_config()
    command.downgrade(cfg, "0017")
    ids = [uuid.uuid4() for _ in range(2)]
    try:
        assert "wrong_searches" not in columns(engine, "hunt_runs")
        with engine.begin() as conn:
            conn.execute(text("INSERT INTO users (id, email) VALUES (:u, 'hunter@example.com')"), {"u": ids[0]})
            conn.execute(text("INSERT INTO players (id, user_id) VALUES (:p, :u)"), {"p": ids[1], "u": ids[0]})
            for day, mystery, done in [(1, '{"clues": [{"id": 0}]}', None), (2, '{"clues": [{"id": 0}]}', "now()"), (3, '{"clues": [{"id": 0, "riddle": "?"}], "who": "guide"}', None)]:
                conn.execute(text(f"INSERT INTO hunt_runs (player_id, day, mystery, found, links, locked, hints, started_at, finished_at) VALUES (:p, :d, CAST(:m AS jsonb), '[]', '[]', '[]', '[]', now(), {done or 'NULL'})"), {"p": ids[1], "d": day, "m": mystery})
        command.upgrade(cfg, "head")
        with engine.begin() as conn:
            assert conn.execute(text("SELECT day, wrong_searches FROM hunt_runs ORDER BY day")).all() == [(2, 0), (3, 0)]
    finally:
        command.upgrade(cfg, "head")
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM users WHERE id = :u"), {"u": ids[0]})


def test_0019_removes_only_unfinished_hunts_of_the_old_kind(engine):
    cfg = alembic_config()
    command.downgrade(cfg, "0018")
    ids = [uuid.uuid4() for _ in range(2)]
    try:
        with engine.begin() as conn:
            conn.execute(text("INSERT INTO users (id, email) VALUES (:u, 'hunter@example.com')"), {"u": ids[0]})
            conn.execute(text("INSERT INTO players (id, user_id) VALUES (:p, :u)"), {"p": ids[1], "u": ids[0]})
            for day, mystery, done in [(1, '{"figures": []}', None), (2, '{"figures": []}', "now()"), (3, '{"who": "guide"}', None)]:
                conn.execute(text(f"INSERT INTO hunt_runs (player_id, day, mystery, found, links, locked, hints, started_at, finished_at) VALUES (:p, :d, CAST(:m AS jsonb), '[]', '[]', '[]', '[]', now(), {done or 'NULL'})"), {"p": ids[1], "d": day, "m": mystery})
        command.upgrade(cfg, "head")
        with engine.begin() as conn:
            assert conn.execute(text("SELECT day FROM hunt_runs ORDER BY day")).scalars().all() == [2, 3]
        assert not {"links", "locked", "wrong_links", "wrong_checks"} & set(columns(engine, "hunt_runs"))
    finally:
        command.upgrade(cfg, "head")
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM users WHERE id = :u"), {"u": ids[0]})


def test_0020_removes_only_unfinished_hunts_with_the_long_trail(engine):
    cfg = alembic_config()
    command.downgrade(cfg, "0019")
    ids = [uuid.uuid4() for _ in range(2)]
    try:
        with engine.begin() as conn:
            conn.execute(text("INSERT INTO users (id, email) VALUES (:u, 'hunter@example.com')"), {"u": ids[0]})
            conn.execute(text("INSERT INTO players (id, user_id) VALUES (:p, :u)"), {"p": ids[1], "u": ids[0]})
            for day, clues, done in [(1, 9, "NULL"), (2, 9, "now()"), (3, 4, "NULL")]:
                m = '{"who": "guide", "clues": [' + ", ".join(["{}"] * clues) + "]}"
                conn.execute(text(f"INSERT INTO hunt_runs (player_id, day, mystery, found, hints, started_at, finished_at) VALUES (:p, :d, CAST(:m AS jsonb), '[]', '[]', now(), {done})"), {"p": ids[1], "d": day, "m": m})
        command.upgrade(cfg, "head")
        with engine.begin() as conn:
            assert conn.execute(text("SELECT day FROM hunt_runs ORDER BY day")).scalars().all() == [2, 3]
    finally:
        command.upgrade(cfg, "head")
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM users WHERE id = :u"), {"u": ids[0]})
