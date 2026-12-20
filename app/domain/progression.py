"""What changes when a game ends: streak, learned words and badges. Pure functions."""
from collections.abc import Callable
from dataclasses import dataclass, field, replace

from app.domain.rules import HINT_AFTER, Mode


@dataclass(frozen=True)
class Stats:
    streak: int = 0
    best: int = 0
    last_played_day: int | None = None  # the Nepal day of the last finished word, win or loss
    played: int = 0
    wins: int = 0
    learned: tuple[str, ...] = ()
    badges: tuple[str, ...] = ()


@dataclass(frozen=True)
class GameFacts:
    won: bool
    tries: int
    total: int  # words in the list
    hints: int


@dataclass(frozen=True)
class Badge:
    id: str
    name: str
    desc: str
    earned: Callable[[Stats, GameFacts], bool]


@dataclass(frozen=True)
class FinishResult:
    stats: Stats
    unlocked: tuple[Badge, ...] = field(default=())


def record_finish(stats: Stats | None, *, day: int, won: bool, word: str, mode: Mode = "daily") -> Stats:
    """Streak and learned-word bookkeeping after a finished word of any kind, on Nepal day `day`.

    The first finished word of a day adds 1 to the streak if the day before also had one, and otherwise starts it at 1.
    More words the same day change nothing, and a loss never resets the streak. Played and wins still count daily games
    only.
    """
    s = stats or Stats()
    last = s.last_played_day
    if last is not None and day <= last:
        streak = s.streak  # today is already counted
    elif last == day - 1:
        streak = s.streak + 1
    else:
        streak = 1
    s = replace(s, streak=streak, best=max(s.best, streak), last_played_day=max(day, last or day))
    if mode == "daily":
        s = replace(s, played=s.played + 1, wins=s.wins + (1 if won else 0))
    learned = s.learned if word in s.learned else (*s.learned, word)
    return replace(s, learned=learned)


def live_streak(stats: Stats | None, today: int) -> int:
    """A streak is only alive if a word was finished today or yesterday."""
    if stats is None or stats.last_played_day is None:
        return 0
    return stats.streak if today - stats.last_played_day <= 1 else 0


# New badges are new rows here; nothing else changes.
BADGES: tuple[Badge, ...] = (
    Badge("first-word", "First word", "Learn your first word", lambda s, f: len(s.learned) >= 1),
    Badge(
        "no-hints",
        "No hints needed",
        f"Solve a word in {HINT_AFTER} tries or fewer without buying a hint",
        lambda s, f: f.won and f.tries <= HINT_AFTER and f.hints == 0,
    ),
    Badge("sharp-eye", "Sharp eye", "Solve a word in 2 tries or fewer", lambda s, f: f.won and f.tries <= 2),
    Badge("streak-3", "On fire", "Reach a 3-day streak", lambda s, f: s.best >= 3),
    Badge("streak-7", "Week warrior", "Reach a 7-day streak", lambda s, f: s.best >= 7),
    Badge("words-10", "Bookworm", "Learn 10 words", lambda s, f: len(s.learned) >= 10),
    Badge("words-25", "Word collector", "Learn 25 words", lambda s, f: len(s.learned) >= 25),
    Badge("words-all", "Walking dictionary", "Learn every word", lambda s, f: len(s.learned) >= f.total),
)


def finish_game(
    stats: Stats | None,
    *,
    mode: Mode,
    day: int,
    won: bool,
    word: str,
    tries: int,
    total: int,
    hints: int = 0,
) -> FinishResult:
    """Everything that changes when a game ends: streak, learned words and new badges. Points are worked out by the boards."""
    nxt = record_finish(stats, day=day, won=won, word=word, mode=mode)
    facts = GameFacts(won=won, tries=tries, total=total, hints=hints)
    unlocked = tuple(b for b in BADGES if b.id not in nxt.badges and b.earned(nxt, facts))
    nxt = replace(nxt, badges=(*nxt.badges, *(b.id for b in unlocked)))
    return FinishResult(stats=nxt, unlocked=unlocked)
