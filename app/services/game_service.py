"""Starting games, guessing and buying hints. The only code that reads a game's answer.

Every call that changes a game locks its row (SELECT ... FOR UPDATE), so two simultaneous requests
can never exceed 6 guesses, double-apply a hint, or credit XP twice. Lock order is game then player;
start_game locks the player first but only touches games of earlier days, so they cannot deadlock.
"""
import random as _random
import uuid
from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.db.models import Game, LearnedWord, Player
from app.domain.progression import FinishResult, finish_game
from app.domain.rules import (
    MAX_GUESSES,
    MAX_PAID_HINTS,
    WORD_LENGTH,
    Mark,
    Mode,
    daily_index,
    free_hint_positions,
    next_hint_index,
    normalize_guess,
    practice_index,
    reveal_letters,
    score_guess,
)
from app.domain.words import TOTAL_WORDS, WORDS, WordEntry, entry_for, is_allowed_guess
from app.services.errors import GameError
from app.services.player_service import apply_stats, lock_player, stats_of


@dataclass(frozen=True)
class Clue:
    pos: str
    meaning: str


@dataclass(frozen=True)
class Row:
    guess: str
    marks: list[Mark]


@dataclass(frozen=True)
class GameView:
    """What the player may see of a game. The answer's entry is only set once the game is over."""

    game_id: uuid.UUID
    mode: Mode
    day: int | None
    clue: Clue
    rows: list[Row]
    hint: list[str | None]
    bought: list[int]
    can_buy_hint: bool
    done: bool
    won: bool
    entry: WordEntry | None


@dataclass(frozen=True)
class GameOutcome:
    view: GameView
    result: FinishResult | None  # set only by the guess that ends the game


def _entry(game: Game) -> WordEntry:
    entry = entry_for(game.word)
    assert entry is not None, f"game {game.id} has a word that is not in the list"
    return entry


def _shown(answer: str, guesses: list[str], bought: list[int]) -> list[int]:
    return sorted({*free_hint_positions(answer, guesses), *bought})


def view_of(game: Game) -> GameView:
    entry = _entry(game)
    answer, guesses, bought = game.word, list(game.guesses), list(game.bought)
    done = game.status in ("won", "lost")
    shown = _shown(answer, guesses, bought)
    return GameView(
        game_id=game.id,
        mode=game.mode,  # type: ignore[arg-type]
        day=game.day,
        clue=Clue(pos=entry.pos, meaning=entry.meaning),
        rows=[Row(g, score_guess(g, answer)) for g in guesses],
        hint=reveal_letters(answer, shown),
        bought=bought,
        can_buy_hint=not done and len(bought) < MAX_PAID_HINTS and next_hint_index(answer, guesses, shown) is not None,
        done=done,
        won=game.won,
        entry=entry if done else None,
    )


def start_game(
    session: Session,
    player: Player,
    mode: str,
    today: int,
    *,
    remember: bool = True,
    random: Callable[[], float] = _random.random,
) -> GameView:
    """Today's daily game, or the unfinished practice game, created if there is none; resumed otherwise."""
    if mode not in ("daily", "practice"):
        raise GameError("bad-request", 'mode must be "daily" or "practice".')
    player = lock_player(session, player.id)  # serialises game creation per player
    if mode == "daily":
        # An unfinished game from an earlier day is dropped: no XP, no streak change, no learned word.
        session.execute(
            update(Game)
            .where(Game.player_id == player.id, Game.mode == "daily", Game.status == "in_progress", Game.day < today)
            .values(status="abandoned")
        )
        game = session.scalar(select(Game).where(Game.player_id == player.id, Game.mode == "daily", Game.day == today))
        if game is None:
            game = Game(player_id=player.id, mode="daily", day=today, word=WORDS[daily_index(today, TOTAL_WORDS)].word)
    else:
        game = session.scalar(
            select(Game).where(Game.player_id == player.id, Game.mode == "practice", Game.status == "in_progress")
        )
        if game is None:
            learned = list(session.scalars(select(LearnedWord.word).where(LearnedWord.player_id == player.id)))
            index = practice_index(TOTAL_WORDS, daily_index(today, TOTAL_WORDS), learned, WORDS, random)
            game = Game(player_id=player.id, mode="practice", day=None, word=WORDS[index].word)
    session.add(game)
    if remember:
        player.last_mode = mode
    session.flush()
    return view_of(game)


def _lock_game(session: Session, player: Player, game_id: uuid.UUID, today: int) -> Game:
    stmt = select(Game).where(Game.id == game_id, Game.player_id == player.id).with_for_update()
    game = session.execute(stmt).scalar_one_or_none()
    expired = game is not None and game.mode == "daily" and game.status == "in_progress" and game.day != today
    if game is None or game.status == "abandoned" or expired:
        raise GameError("unknown-puzzle", "Unknown puzzle.")
    return game


def submit_guess(session: Session, player: Player, game_id: uuid.UUID, raw_guess: object, today: int) -> GameOutcome:
    """Checks one guess. When it ends the game, also settles XP, streak, learned words and badges."""
    game = _lock_game(session, player, game_id, today)
    if game.status == "won":
        raise GameError("bad-request", "The game was already won.")
    if game.status == "lost":
        raise GameError("bad-request", "The game is already over.")
    guess = normalize_guess(raw_guess)
    if guess is None:
        raise GameError("bad-request", f"Guesses must be {WORD_LENGTH} letters.")
    if not is_allowed_guess(guess):
        raise GameError("not-a-word", f'"{guess}" is not in the word list.')

    game.guesses = [*game.guesses, guess]  # a new list, so the change is saved
    won = guess == game.word
    result: FinishResult | None = None
    if won or len(game.guesses) >= MAX_GUESSES:
        game.status, game.won = ("won" if won else "lost"), won
        result = _settle(session, player, game, today)
    session.flush()
    return GameOutcome(view_of(game), result)


def buy_hint(session: Session, player: Player, game_id: uuid.UUID, today: int) -> GameView:
    """Reveals one more letter. Does nothing (and costs nothing) when the game is over or no hint is left."""
    game = _lock_game(session, player, game_id, today)
    guesses, bought = list(game.guesses), list(game.bought)
    if game.status == "in_progress" and len(bought) < MAX_PAID_HINTS:
        index = next_hint_index(game.word, guesses, _shown(game.word, guesses, bought))
        if index is not None:
            game.bought = [*bought, index]
            session.flush()
    return view_of(game)


def _settle(session: Session, player: Player, game: Game, today: int) -> FinishResult:
    locked = lock_player(session, player.id)
    old = stats_of(session, locked)
    result = finish_game(
        old,
        mode=game.mode,  # type: ignore[arg-type]
        day=game.day if game.day is not None else today,
        won=game.won,
        word=game.word,
        tries=len(game.guesses),
        total=TOTAL_WORDS,
        hints=len(game.bought),
    )
    apply_stats(session, locked, old, result.stats)
    locked.intro_seen = True
    return result
