"""How a finished word relates to its cluster, and what may be told before the daily word is learned. Pure."""
from collections.abc import Collection
from dataclasses import dataclass

from app.domain.words import Cluster


@dataclass(frozen=True)
class Relation:
    theme: str
    type: str | None  # how a related word relates to the daily word; None for the daily word itself
    note: str | None  # one line about that link; withheld until the daily word is learned
    daily_word: str | None  # withheld until the daily word is learned
    learned_in_cluster: tuple[str, ...]  # the related words already learned, in cluster order (never the daily word)
    remaining: int  # how many related words are still to learn: a count only, never the words


def relation_for(cluster: Cluster, word: str, learned: Collection[str], *, past: bool = False) -> Relation:
    """The relation block for a finished word. `learned` is the player's learned words, including `word` itself.

    A related word's note and the daily word's name can give the daily answer away, so both stay out until the player
    has learned the daily word. Once the cluster's day is over (`past`) the daily word can no longer be played, so there
    is nothing left to give away and they are shown: a practice word carried over to the next day would otherwise never
    unlock.
    """
    daily = cluster.daily.word
    done = tuple(r.entry.word for r in cluster.related if r.entry.word in learned)
    remaining = len(cluster.related) - len(done)
    if word == daily:
        return Relation(cluster.theme, None, None, daily, done, remaining)
    link = next((r for r in cluster.related if r.entry.word == word), None)
    if link is None:
        raise ValueError(f"{word!r} is not in cluster {cluster.id!r}")
    unlocked = past or daily in learned
    return Relation(cluster.theme, link.relation, link.note if unlocked else None, daily if unlocked else None, done, remaining)
