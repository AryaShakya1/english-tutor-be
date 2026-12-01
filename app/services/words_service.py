from dataclasses import dataclass, fields
from datetime import date, datetime

from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session

from app.db.models import LearnedWord, Player
from app.domain.clock import date_of, range_bounds
from app.domain.progression import live_streak
from app.domain.relations import Relation, relation_for
from app.domain.words import WordEntry, cluster_day, cluster_of, entry_for
from app.services.errors import GameError
from app.services.player_service import stats_of

# Whole Nepal days since 1970-01-01 of a timestamp: the same arithmetic as migration 0004.
_NEPAL_DAY = func.floor((func.extract("epoch", LearnedWord.learned_at) + 20700) / 86400)


def learned_entry(session: Session, player: Player, word: str) -> WordEntry:
    """A word's dictionary entry, only for words this player has learned (so unplayed answers stay hidden)."""
    entry = entry_for(word)
    learned = entry is not None and session.scalar(
        select(exists().where(LearnedWord.player_id == player.id, LearnedWord.word == word))
    )
    if entry is None or not learned:
        raise GameError("unknown-puzzle", "Not a word in the list.")
    return entry


@dataclass(frozen=True)
class LearnedView(WordEntry):
    """A learned word: its entry, when it was learned and how it relates to its cluster."""

    learned_at: datetime | None = None
    relation: Relation | None = None


@dataclass(frozen=True)
class LearnedList:
    range: str
    from_date: date | None  # the first Nepal date of the range; None for "all"
    to_date: date  # the last Nepal date of the range
    count: int
    streak: int  # the live streak, so the page can show its chip
    words: tuple[LearnedView, ...]  # newest first


def learned_words(session: Session, player: Player, range_name: object, today: int) -> LearnedList:
    """The player's learned words in a Nepal-time range (day, week, month or all), newest first, each with its relation."""
    try:
        first, last = range_bounds(range_name, today)  # type: ignore[arg-type]
    except ValueError:
        raise GameError("bad-request", "Choose day, week, month or all.") from None
    stmt = select(LearnedWord).where(LearnedWord.player_id == player.id)
    if first is not None:
        stmt = stmt.where(_NEPAL_DAY >= first)
    rows = session.scalars(stmt.where(_NEPAL_DAY <= last).order_by(LearnedWord.learned_at.desc(), LearnedWord.id.desc())).all()
    everything = set(session.scalars(select(LearnedWord.word).where(LearnedWord.player_id == player.id)))
    words = []
    for row in rows:
        entry = entry_for(row.word)
        if entry is None:  # a word that has left the list; nothing to show
            continue
        cluster = cluster_of(row.word)
        relation = (
            relation_for(cluster, row.word, everything, past=cluster_day(cluster) < today) if cluster is not None else None
        )
        words.append(LearnedView(**{f.name: getattr(entry, f.name) for f in fields(WordEntry)}, learned_at=row.learned_at, relation=relation))
    return LearnedList(
        range=str(range_name),
        from_date=None if first is None else date_of(first),
        to_date=date_of(last),
        count=len(words),
        streak=live_streak(stats_of(session, player), today),
        words=tuple(words),
    )
