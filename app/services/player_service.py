"""Players and their progress: lookup, stats from and to the database, and the `me` view."""
import uuid
from dataclasses import dataclass, replace
from datetime import datetime

from sqlalchemy import exists, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.db.models import Game, LearnedWord, Player, PlayerBadge
from app.domain.clock import next_daily_at, npt_day_number
from app.domain.progression import BADGES, Badge, Level, Stats, level_for, live_streak
from app.domain.rules import Mode
from app.domain.words import TOTAL_WORDS


def get_or_create_player(session: Session, player_id: uuid.UUID) -> Player:
    """The player for this id, created with zeroed stats on first sight (safe under concurrent first calls)."""
    session.execute(pg_insert(Player).values(id=player_id).on_conflict_do_nothing(index_elements=["id"]))
    player = session.get(Player, player_id)
    assert player is not None
    return player


def lock_player(session: Session, player_id: uuid.UUID) -> Player:
    """The player row, locked until the transaction ends and freshly read, so progress updates never interleave."""
    stmt = select(Player).where(Player.id == player_id).with_for_update().execution_options(populate_existing=True)
    return session.execute(stmt).scalar_one()


def stats_of(session: Session, player: Player) -> Stats:
    learned = session.scalars(select(LearnedWord.word).where(LearnedWord.player_id == player.id).order_by(LearnedWord.id))
    badges = session.scalars(select(PlayerBadge.badge_id).where(PlayerBadge.player_id == player.id).order_by(PlayerBadge.id))
    return Stats(
        streak=player.streak,
        best=player.best,
        last_win_day=player.last_win_day,
        played=player.played,
        wins=player.wins,
        learned=tuple(learned),
        xp=player.xp,
        badges=tuple(badges),
    )


def apply_stats(session: Session, player: Player, old: Stats, new: Stats) -> None:
    """Writes `new` stats to the player, adding only the learned words and badges that are new."""
    player.xp, player.streak, player.best = new.xp, new.streak, new.best
    player.last_win_day, player.played, player.wins = new.last_win_day, new.played, new.wins
    for word in new.learned:
        if word not in old.learned:
            session.execute(
                pg_insert(LearnedWord).values(player_id=player.id, word=word).on_conflict_do_nothing()
            )
    for badge_id in new.badges:
        if badge_id not in old.badges:
            session.execute(
                pg_insert(PlayerBadge).values(player_id=player.id, badge_id=badge_id).on_conflict_do_nothing()
            )


@dataclass(frozen=True)
class Me:
    today: int  # Nepal day number
    next_daily_at: datetime
    total: int  # words in the list
    stats: Stats  # streak is the live streak
    level: Level
    badge_catalog: tuple[Badge, ...]
    last_mode: Mode | None
    intro_seen: bool
    has_saved_practice: bool
    resume_mode: Mode  # which game the app should open on load


def me_view(session: Session, player: Player, now: datetime) -> Me:
    today = npt_day_number(now)
    stats = stats_of(session, player)
    daily_done = session.scalar(
        select(exists().where(
            Game.player_id == player.id, Game.mode == "daily", Game.day == today, Game.status.in_(("won", "lost"))
        ))
    )
    has_practice = session.scalar(
        select(exists().where(Game.player_id == player.id, Game.mode == "practice", Game.status == "in_progress"))
    )
    # Today's game comes first; once it is over, an unfinished practice game reopens if practice is what
    # the player last chose.
    resume: Mode = "practice" if (player.last_mode == "practice" and daily_done and has_practice) else "daily"
    live = replace(stats, streak=live_streak(stats, today))
    return Me(
        today=today,
        next_daily_at=next_daily_at(today),
        total=TOTAL_WORDS,
        stats=live,
        level=level_for(stats.xp),
        badge_catalog=BADGES,
        last_mode=player.last_mode,  # type: ignore[arg-type]
        intro_seen=player.intro_seen,
        has_saved_practice=bool(has_practice),
        resume_mode=resume,
    )
