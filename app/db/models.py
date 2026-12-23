"""Player progress and games. The answer of a game lives only here and in the word list."""
import uuid
from datetime import datetime

from sqlalchemy import (
    ARRAY,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class User(Base):
    """Who someone is. Game progress lives on the one Player linked to the user."""

    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(320), unique=True)  # trimmed and lower-cased before it is stored
    password_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)  # null for Google-only users
    name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    username: Mapped[str | None] = mapped_column(String(20), unique=True, nullable=True)  # lower-case, set by the person in Settings
    picture: Mapped[str | None] = mapped_column(String(2048), nullable=True)  # a Google profile picture's https link
    role: Mapped[str] = mapped_column(String(16), default="user", server_default="user")
    email_verified: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)  # last session start or renewal
    terms_accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)  # null for accounts made before the Terms existed
    terms_version: Mapped[str | None] = mapped_column(String(16), nullable=True)  # which Terms text they accepted (auth_service.TERMS_VERSION)
    solo_chosen: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))  # picked "play solo" on the chooser
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    player: Mapped["Player"] = relationship(back_populates="user", uselist=False, passive_deletes=True)
    identities: Mapped[list["AuthIdentity"]] = relationship(cascade="all, delete-orphan", passive_deletes=True)

    @property
    def provider(self) -> str:
        """How they sign in, for display: "google" once a Google account is linked, else "password"."""
        return "google" if any(i.provider == "google" for i in self.identities) else "password"


class AuthIdentity(Base):
    """One way a user proves who they are (a password, a Google account). More providers add rows, not columns."""

    __tablename__ = "auth_identities"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    provider: Mapped[str] = mapped_column(String(16))
    provider_user_id: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        UniqueConstraint("provider", "provider_user_id", name="uq_auth_identities_provider_user"),
        CheckConstraint("provider IN ('password', 'google')", name="ck_auth_identities_provider"),
    )


class RefreshToken(Base):
    """A login session. Only the SHA-256 of the cookie value is stored; tokens of one login share a family."""

    __tablename__ = "refresh_tokens"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    family_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class EmailVerification(Base):
    """A pending "prove this address is yours" link. Only the keyed hash of the token is stored; the token travels in the email."""

    __tablename__ = "email_verifications"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AuthAttempt(Base):
    """Rate-limit counters, kept in Postgres so every app instance sees the same count."""

    __tablename__ = "auth_attempts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    scope: Mapped[str] = mapped_column(String(32))  # e.g. login-email, auth-ip, signup-ip
    key: Mapped[str] = mapped_column(String(320))  # the email or IP the limit applies to
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")

    __table_args__ = (UniqueConstraint("scope", "key", "window_start", name="uq_auth_attempts_scope_key_window"),)


class Player(Base):
    __tablename__ = "players"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True)
    user: Mapped["User"] = relationship(back_populates="player")
    xp: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    streak: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    best: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    last_played_day: Mapped[int | None] = mapped_column(Integer, nullable=True)  # Nepal day of the last finished word
    played: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    wins: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    intro_seen: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    last_mode: Mapped[str | None] = mapped_column(String(16), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    learned: Mapped[list["LearnedWord"]] = relationship(order_by="LearnedWord.id", cascade="all, delete-orphan")
    badges: Mapped[list["PlayerBadge"]] = relationship(order_by="PlayerBadge.id", cascade="all, delete-orphan")

    __table_args__ = (CheckConstraint("last_mode IN ('daily', 'practice')", name="ck_players_last_mode"),)


class LearnedWord(Base):
    __tablename__ = "learned_words"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)  # keeps learning order
    player_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("players.id", ondelete="CASCADE"))
    word: Mapped[str] = mapped_column(String(5))
    learned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (UniqueConstraint("player_id", "word", name="uq_learned_words_player_word"),)


class PlayerBadge(Base):
    __tablename__ = "player_badges"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)  # keeps unlock order
    player_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("players.id", ondelete="CASCADE"))
    badge_id: Mapped[str] = mapped_column(String(32))

    __table_args__ = (UniqueConstraint("player_id", "badge_id", name="uq_player_badges_player_badge"),)


class Game(Base):
    __tablename__ = "games"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    player_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("players.id", ondelete="CASCADE"), index=True)
    mode: Mapped[str] = mapped_column(String(16))
    day: Mapped[int | None] = mapped_column(Integer, nullable=True)  # Nepal day number; daily games only
    # The Nepal day this game was started on: what the daily limit counts. Defaults to today's Nepal day in the database.
    started_day: Mapped[int] = mapped_column(
        Integer, server_default=text("floor((extract(epoch from now()) + 20700) / 86400)::int")
    )
    cluster_id: Mapped[str | None] = mapped_column(String(32), nullable=True)  # the cluster the word belongs to
    word: Mapped[str] = mapped_column(String(5))  # the answer
    guesses: Mapped[list[str]] = mapped_column(ARRAY(Text), default=list, server_default=text("'{}'"))
    bought: Mapped[list[int]] = mapped_column(ARRAY(Integer), default=list, server_default=text("'{}'"))
    status: Mapped[str] = mapped_column(String(16), default="in_progress", server_default="in_progress")
    won: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)  # null until won/lost, and for old games

    __table_args__ = (
        CheckConstraint("mode IN ('daily', 'practice')", name="ck_games_mode"),
        CheckConstraint("status IN ('in_progress', 'won', 'lost', 'abandoned')", name="ck_games_status"),
        CheckConstraint(
            "(mode = 'daily' AND day IS NOT NULL) OR (mode = 'practice' AND day IS NULL)", name="ck_games_day_matches_mode"
        ),
        Index("ix_games_player_started_day", "player_id", "started_day"),
        # One daily game per player per day.
        Index("uq_games_daily_per_day", "player_id", "day", unique=True, postgresql_where=text("mode = 'daily'")),
        # At most one unfinished practice game per player.
        Index(
            "uq_games_one_active_practice",
            "player_id",
            unique=True,
            postgresql_where=text("mode = 'practice' AND status = 'in_progress'"),
        ),
    )


class GameEvent(Base):
    """One accepted guess or bought hint, with when it happened. Read only by the super-admin timeline."""

    __tablename__ = "game_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)  # also the order of events that share a time
    game_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("games.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(16))  # "guess" or "hint"
    value: Mapped[str] = mapped_column(String(16))  # the guess, or the letter position a hint revealed
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        CheckConstraint("kind IN ('guess', 'hint')", name="ck_game_events_kind"),
        Index("ix_game_events_game_created", "game_id", "created_at"),
    )


class CrosswordRun(Base):
    """One player's go at one day's crossword. `letters` is 25 characters, row by row: `#` for a block, `.` for an empty cell."""

    __tablename__ = "crossword_runs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    player_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("players.id", ondelete="CASCADE"))
    day: Mapped[int] = mapped_column(Integer)  # Nepal day number of the puzzle
    letters: Mapped[str] = mapped_column(String(25))
    hints_used: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    status: Mapped[str] = mapped_column(String(16), default="in_progress", server_default="in_progress")
    solved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        CheckConstraint("status IN ('in_progress', 'solved', 'revealed')", name="ck_crossword_runs_status"),
        UniqueConstraint("player_id", "day", name="uq_crossword_runs_player_day"),
    )


class WorldKnown(Base):
    """One thing a player knows about a country: its flag, its capital or its place. A wrong answer takes the row away."""

    __tablename__ = "world_known"

    player_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("players.id", ondelete="CASCADE"), primary_key=True)
    code: Mapped[str] = mapped_column(String(2), primary_key=True)
    kind: Mapped[str] = mapped_column(String(8), primary_key=True)


class WorldRound(Base):
    """A player's current round of the world explorer. `items` are the questions, `results` a true or false for each answered one."""

    __tablename__ = "world_rounds"

    player_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("players.id", ondelete="CASCADE"), primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid)  # a new one for every round
    mode: Mapped[str] = mapped_column(String(8))
    region: Mapped[str] = mapped_column(String(16))
    items: Mapped[list] = mapped_column(JSONB)
    results: Mapped[list] = mapped_column(JSONB)


class WhereRun(Base):
    """One player's go at one day's "Where am I?". `points` has one number for each country already answered; `shown` (clues
    on screen) and `misses` (wrong guesses) are about the open one."""

    __tablename__ = "where_runs"

    player_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("players.id", ondelete="CASCADE"), primary_key=True)
    day: Mapped[int] = mapped_column(Integer, primary_key=True)  # Nepal day number
    codes: Mapped[list] = mapped_column(JSONB)
    points: Mapped[list] = mapped_column(JSONB)
    misses: Mapped[list] = mapped_column(JSONB)
    shown: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    score: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class HuntRun(Base):
    """One player's go at one day's Clue Hunt. The hunt is kept as it was when they began, so a later change to how
    hunts are made never changes a game under someone's hands."""

    __tablename__ = "hunt_runs"

    player_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("players.id", ondelete="CASCADE"), primary_key=True)
    day: Mapped[int] = mapped_column(Integer, primary_key=True)  # Nepal day number
    mystery: Mapped[dict] = mapped_column(JSONB)
    found: Mapped[list] = mapped_column(JSONB)  # clue ids; they are found in order
    hints: Mapped[list] = mapped_column(JSONB)  # the clue each hint was bought for
    pointed: Mapped[int | None] = mapped_column(Integer, nullable=True)  # the hidden clue a hint is showing the way to
    wrong_searches: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    score: Mapped[int] = mapped_column(Integer, default=0, server_default="0")  # 0 until solved
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Team(Base):
    """A group of up to 12 players. `name_key` is the trimmed, case-folded name: the app-wide uniqueness check."""

    __tablename__ = "teams"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(40))
    name_key: Mapped[str] = mapped_column(String(160), unique=True)
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    members: Mapped[list["TeamMember"]] = relationship(cascade="all, delete-orphan", passive_deletes=True)


class TeamMember(Base):
    __tablename__ = "team_members"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    team_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("teams.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(16), default="member", server_default="member")  # creator | member
    is_default: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    joined_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        UniqueConstraint("team_id", "user_id", name="uq_team_members_team_user"),
        CheckConstraint("role IN ('creator', 'member')", name="ck_team_members_role"),
        # A user has at most one default team.
        Index("uq_team_members_one_default", "user_id", unique=True, postgresql_where=text("is_default")),
    )


class TeamInvite(Base):
    """A single-use way into a team: a short join code (kind 'code') or a link emailed to one address (kind 'email').
    Only the keyed hash of the code or token is stored."""

    __tablename__ = "team_invites"
    __table_args__ = (
        # One live email invite per team and address; the service revokes an older unused one before inserting.
        Index(
            "uq_team_invites_live_email", "team_id", "email", unique=True,
            postgresql_where=text("kind = 'email' AND used_at IS NULL AND revoked_at IS NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    team_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("teams.id", ondelete="CASCADE"), index=True)
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    kind: Mapped[str] = mapped_column(String(10), server_default="code")
    email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    used_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TeamEvent(Base):
    """Something a teammate did, shown in the team's activity feed. Holds counts and results only: never a word, a guess or an email.
    `ref` makes a repeat harmless (a game id, a run id, or "<days>:<day>" for a streak milestone; empty for a join)."""

    __tablename__ = "team_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    team_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("teams.id", ondelete="CASCADE"))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(16))  # word | crossword | joined | streak | started
    detail: Mapped[dict] = mapped_column(JSONB, default=dict, server_default=text("'{}'::jsonb"))
    ref: Mapped[str] = mapped_column(String(64), default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        CheckConstraint("kind IN ('word', 'crossword', 'joined', 'streak', 'started')", name="ck_team_events_kind"),
        UniqueConstraint("team_id", "kind", "user_id", "ref", name="uq_team_events_once"),
        Index("ix_team_events_team_created", "team_id", text("created_at DESC")),
        # A team milestone is one line for the team, whoever finished first that day.
        Index("uq_team_events_streak_once", "team_id", "ref", unique=True, postgresql_where=text("kind = 'streak'")),
    )
