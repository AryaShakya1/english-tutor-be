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
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class Player(Base):
    __tablename__ = "players"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    xp: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    streak: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    best: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    last_win_day: Mapped[int | None] = mapped_column(Integer, nullable=True)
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
    word: Mapped[str] = mapped_column(String(5))  # the answer
    guesses: Mapped[list[str]] = mapped_column(ARRAY(Text), default=list, server_default=text("'{}'"))
    bought: Mapped[list[int]] = mapped_column(ARRAY(Integer), default=list, server_default=text("'{}'"))
    status: Mapped[str] = mapped_column(String(16), default="in_progress", server_default="in_progress")
    won: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        CheckConstraint("mode IN ('daily', 'practice')", name="ck_games_mode"),
        CheckConstraint("status IN ('in_progress', 'won', 'lost', 'abandoned')", name="ck_games_status"),
        CheckConstraint(
            "(mode = 'daily' AND day IS NOT NULL) OR (mode = 'practice' AND day IS NULL)", name="ck_games_day_matches_mode"
        ),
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
