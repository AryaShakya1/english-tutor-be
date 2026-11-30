"""Daily Word rules: pure functions with no database, HTTP or clock access.

Ported from the original browser/server code (english-tutor src/lib/wordgame.ts),
so the same inputs give the same marks, hints and daily word as before.
"""
import re
from collections.abc import Callable, Sequence
from typing import Any, Literal

WORD_LENGTH = 5
MAX_GUESSES = 6
HINT_AFTER = 3  # wrong guesses before the first letter is shown free
HINT_COST = 30  # XP taken off a game's reward for each paid hint
MAX_PAID_HINTS = 2

STEP = 7919  # prime: walks the whole list before repeating when gcd(STEP, length) = 1

Mark = Literal["hit", "near", "miss"]
Mode = Literal["daily", "practice"]

_GUESS = re.compile(r"[a-z]+", re.ASCII)


def normalize_guess(value: Any) -> str | None:
    """Lowercases and checks a guess; None when it is not exactly WORD_LENGTH letters."""
    if not isinstance(value, str):
        return None
    guess = value.strip().lower()
    return guess if len(guess) == WORD_LENGTH and _GUESS.fullmatch(guess) else None


def score_guess(guess: str, answer: str) -> list[Mark]:
    """Marks each letter. A repeated letter is only "near" as often as it is still unmatched in the answer."""
    marks: list[Mark] = ["miss"] * len(guess)
    left: dict[str, int] = {}
    for i, a in enumerate(answer):
        if guess[i] == a:
            marks[i] = "hit"
        else:
            left[a] = left.get(a, 0) + 1
    for i, ch in enumerate(guess):
        if marks[i] == "hit":
            continue
        if left.get(ch, 0) > 0:
            marks[i] = "near"
            left[ch] -= 1
    return marks


def free_hint_positions(answer: str, guesses: Sequence[str]) -> list[int]:
    """Positions the free hint shows: the first letter, once the player has HINT_AFTER wrong guesses."""
    return [0] if sum(1 for g in guesses if g != answer) >= HINT_AFTER else []


def misses_until_free_hint(answer: str, guesses: Sequence[str]) -> int:
    """Wrong guesses still needed before the free first letter appears (0 once it has)."""
    return max(0, HINT_AFTER - sum(1 for g in guesses if g != answer))


def next_hint_index(answer: str, guesses: Sequence[str], shown: Sequence[int]) -> int | None:
    """The position a paid hint reveals.

    The leftmost position that is neither already shown nor placed by a guess. While the
    free first letter is still to come, a paid hint skips it, so the player never pays for
    a letter they would get free. None when nothing useful is left.
    """
    open_positions = [
        i for i in range(len(answer)) if i not in shown and not any(g[i] == answer[i] for g in guesses)
    ]
    if misses_until_free_hint(answer, guesses) > 0:
        for i in open_positions:
            if i != 0:
                return i
    return open_positions[0] if open_positions else None


def reveal_letters(answer: str, shown: Sequence[int]) -> list[str | None]:
    """The answer's letters at the given positions, None elsewhere."""
    return [ch if i in shown else None for i, ch in enumerate(answer)]


def daily_index(day_number: int, length: int) -> int:
    """Today's word index: everyone gets the same one, changing at Nepal midnight."""
    return ((day_number * STEP) % length + length) % length


def practice_index(
    length: int,
    today_index: int,
    learned: Sequence[str],
    words: Sequence[Any],
    random: Callable[[], float],
) -> int:
    """A practice word: random, never today's word, and not one already learned while unlearned words remain.

    `words` are objects with a `.word` attribute; `random` returns a float in [0, 1).
    """
    candidates = [i for i in range(length) if i != today_index]
    fresh = [i for i in candidates if words[i].word not in learned]
    pool = fresh or candidates
    return pool[int(random() * len(pool))]
