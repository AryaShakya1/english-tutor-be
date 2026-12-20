"""Players and their progress: lookup, stats from and to the database, and the `me` view."""
import uuid
from collections.abc import Collection
from dataclasses import dataclass, replace
from datetime import datetime

from sqlalchemy import exists, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.db.models import Game, LearnedWord, Player, PlayerBadge, User
from app.domain.clock import next_daily_at, npt_day_number
from app.services.streak_service import crossword_streak_of
from app.domain.progression import BADGES, Badge, Stats, live_streak
from app.domain.rules import DAILY_LIMIT, Mode
from app.domain.words import TOTAL_WORDS, cluster_for_day
from app.services import team_service


def create_player_for_user(session: Session, user: User) -> Player:
    """The one player (progress) a user owns, created with zeroed stats when the account is made."""
    player = Player(user_id=user.id)
    session.add(player)
    session.flush()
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
        last_played_day=player.last_played_day,
        played=player.played,
        wins=player.wins,
        learned=tuple(learned),
        badges=tuple(badges),
    )


def apply_stats(session: Session, player: Player, old: Stats, new: Stats, now: datetime | None = None) -> None:
    """Writes `new` stats to the player, adding only the learned words and badges that are new.

    `now` is when the new words were learned; the database clock is used when it is not given."""
    player.streak, player.best = new.streak, new.best
    player.last_played_day, player.played, player.wins = new.last_played_day, new.played, new.wins
    for word in new.learned:
        if word not in old.learned:
            session.execute(
                pg_insert(LearnedWord).values(player_id=player.id, word=word, **({"learned_at": now} if now else {})).on_conflict_do_nothing()
            )
    for badge_id in new.badges:
        if badge_id not in old.badges:
            session.execute(
                pg_insert(PlayerBadge).values(player_id=player.id, badge_id=badge_id).on_conflict_do_nothing()
            )


@dataclass(frozen=True)
class DailyLimit:
    max: int
    used: int  # games the player started on this Nepal day (resuming one does not add to it)
    resets_at: datetime  # the next Nepal midnight
    words_left_today: int  # unlearned words in today's cluster; 0 when it is finished or no cluster is scheduled


def games_started_on(session: Session, player_id: uuid.UUID, day: int) -> int:
    """How many games the player started on a Nepal day. This is what the daily limit counts."""
    return session.scalar(select(func.count()).select_from(Game).where(Game.player_id == player_id, Game.started_day == day)) or 0


def daily_limit_of(session: Session, player: Player, today: int, learned: Collection[str] | None = None) -> DailyLimit:
    if learned is None:
        learned = set(session.scalars(select(LearnedWord.word).where(LearnedWord.player_id == player.id)))
    cluster = cluster_for_day(today)
    left = 0 if cluster is None else sum(1 for w in (cluster.daily.word, *(r.entry.word for r in cluster.related)) if w not in learned)
    return DailyLimit(max=DAILY_LIMIT, used=games_started_on(session, player.id, today), resets_at=next_daily_at(today), words_left_today=left)


@dataclass(frozen=True)
class Me:
    user: User
    today: int  # Nepal day number
    next_daily_at: datetime
    total: int  # words in the list
    stats: Stats  # streak is the live streak
    crossword_streak: int
    badge_catalog: tuple[Badge, ...]
    last_mode: Mode | None
    intro_seen: bool
    has_saved_practice: bool
    resume_mode: Mode  # which game the app should open on load
    daily_limit: DailyLimit
    teams: list  # TeamSummary, default first
    default_team_id: uuid.UUID | None
    solo_chosen: bool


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
    teams = team_service.teams_of(session, player.user)
    return Me(
        user=player.user,
        today=today,
        next_daily_at=next_daily_at(today),
        total=TOTAL_WORDS,
        stats=live,
        crossword_streak=crossword_streak_of(session, player, today),
        badge_catalog=BADGES,
        last_mode=player.last_mode,  # type: ignore[arg-type]
        intro_seen=player.intro_seen,
        has_saved_practice=bool(has_practice),
        resume_mode=resume,
        daily_limit=daily_limit_of(session, player, today, set(stats.learned)),
        teams=teams,
        default_team_id=next((t.id for t in teams if t.is_default), None),
        solo_chosen=player.user.solo_chosen,
    )
