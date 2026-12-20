"""Starting games, guessing and buying hints. The only code that reads a game's answer.

Every call that changes a game locks its row (SELECT ... FOR UPDATE), so two simultaneous requests
can never exceed 6 guesses, double-apply a hint, or credit a finish twice. Lock order is game then player;
start_game takes its game locks (dropping yesterday's unfinished daily game) before it locks the player.

Which word a game gets comes from the day's cluster (app/data/clusters.json): the daily word is the cluster's daily
word, a practice word is its next unlearned related word. A player can start at most DAILY_LIMIT games per Nepal day.
"""
import uuid
from dataclasses import dataclass, fields
from datetime import UTC, datetime

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.db.models import Game, GameEvent, LearnedWord, Player
from app.domain.progression import FinishResult, finish_game
from app.domain.relations import Relation, relation_for
from app.domain.rules import (
    DAILY_LIMIT,
    MAX_GUESSES,
    MAX_PAID_HINTS,
    WORD_LENGTH,
    Mark,
    Mode,
    free_hint_positions,
    next_hint_index,
    next_practice_word,
    normalize_guess,
    reveal_letters,
    score_guess,
)
from app.domain.words import TOTAL_WORDS, WordEntry, cluster_day, cluster_for_day, cluster_of, entry_for, is_allowed_guess
from app.services import milestones, team_event_service
from app.services.errors import GameError
from app.services.player_service import DailyLimit, apply_stats, daily_limit_of, games_started_on, lock_player, stats_of


@dataclass(frozen=True)
class Clue:
    pos: str
    meaning: str


@dataclass(frozen=True)
class Row:
    guess: str
    marks: list[Mark]


@dataclass(frozen=True)
class EntryView(WordEntry):
    """A finished game's entry: the dictionary entry plus how the word relates to its cluster."""

    relation: Relation | None = None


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
    entry: EntryView | None


@dataclass(frozen=True)
class GameOutcome:
    view: GameView
    result: FinishResult | None  # set only by the guess that ends the game
    daily_limit: DailyLimit | None  # set with the result: what the day's limit allows now


def _entry(game: Game) -> WordEntry:
    entry = entry_for(game.word)
    assert entry is not None, f"game {game.id} has a word that is not in the list"
    return entry


def _shown(answer: str, guesses: list[str], bought: list[int]) -> list[int]:
    return sorted({*free_hint_positions(answer, guesses), *bought})


def view_of(game: Game, relation: Relation | None = None) -> GameView:
    """The player's view of a game. `relation` is only used once the game is over, and is worked out by `_view`."""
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
        entry=EntryView(**{f.name: getattr(entry, f.name) for f in fields(WordEntry)}, relation=relation) if done else None,
    )


def _learned(session: Session, player: Player) -> set[str]:
    return set(session.scalars(select(LearnedWord.word).where(LearnedWord.player_id == player.id)))


def _view(session: Session, player: Player, game: Game, today: int) -> GameView:
    """view_of, with the finished word's relation to its cluster (told only as far as the leak rule allows)."""
    relation = None
    if game.status in ("won", "lost"):
        cluster = cluster_of(game.word)
        if cluster is not None:
            relation = relation_for(cluster, game.word, _learned(session, player), past=cluster_day(cluster) < today)
    return view_of(game, relation)


def start_game(
    session: Session,
    player: Player,
    mode: str,
    today: int,
    *,
    remember: bool = True,
) -> GameView:
    """Today's daily game, or the unfinished practice game, created if there is none; resumed otherwise.

    Resuming never counts against the daily limit. A new game does: at DAILY_LIMIT it is refused. A refusal is raised
    before the new game is written, so it leaves no game behind.
    """
    if mode not in ("daily", "practice"):
        raise GameError("bad-request", 'mode must be "daily" or "practice".')
    if mode == "daily":
        # An unfinished game from an earlier day is dropped: no streak change, no learned word. This takes game
        # row locks, so it runs before the player lock: guesses lock a game and then the player, and the other order
        # could deadlock with a guess sent at the moment the Nepal day changes.
        session.execute(
            update(Game)
            .where(Game.player_id == player.id, Game.mode == "daily", Game.status == "in_progress", Game.day < today)
            .values(status="abandoned")
        )
    player = lock_player(session, player.id)  # serialises game creation per player
    if mode == "daily":
        game = session.scalar(select(Game).where(Game.player_id == player.id, Game.mode == "daily", Game.day == today))
    else:
        game = session.scalar(
            select(Game).where(Game.player_id == player.id, Game.mode == "practice", Game.status == "in_progress")
        )
    if game is None:
        game = _new_game(session, player, mode, today)
        session.add(game)
    if remember:
        player.last_mode = mode
    session.flush()
    return _view(session, player, game, today)


def _new_game(session: Session, player: Player, mode: str, today: int) -> Game:
    if games_started_on(session, player.id, today) >= DAILY_LIMIT:
        raise GameError("daily-limit", f"You've played your {DAILY_LIMIT} words today.")
    cluster = cluster_for_day(today)
    if cluster is None:
        raise GameError("not-scheduled", "New words are coming.")
    learned = _learned(session, player)
    if mode == "daily":
        word = cluster.daily.word if cluster.daily.word not in learned else None
    else:
        word = next_practice_word(cluster, learned)
    if word is None:
        raise GameError("no-new-words", "You've finished today's words.")
    return Game(
        player_id=player.id,
        mode=mode,
        day=today if mode == "daily" else None,
        word=word,
        started_day=today,
        cluster_id=cluster.id,
    )


def _lock_game(session: Session, player: Player, game_id: uuid.UUID, today: int) -> Game:
    stmt = select(Game).where(Game.id == game_id, Game.player_id == player.id).with_for_update()
    game = session.execute(stmt).scalar_one_or_none()
    expired = game is not None and game.mode == "daily" and game.status == "in_progress" and game.day != today
    if game is None or game.status == "abandoned" or expired:
        raise GameError("unknown-puzzle", "Unknown puzzle.")
    return game


def submit_guess(
    session: Session, player: Player, game_id: uuid.UUID, raw_guess: object, today: int, now: datetime | None = None
) -> GameOutcome:
    """Checks one guess. When it ends the game, also settles streak, learned words and badges.

    `now` is the request's clock: it becomes the time the word was learned (the database clock when not given).
    """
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
    session.add(GameEvent(game_id=game.id, kind="guess", value=guess, created_at=now or datetime.now(UTC)))
    won = guess == game.word
    result: FinishResult | None = None
    if won or len(game.guesses) >= MAX_GUESSES:
        game.status, game.won = ("won" if won else "lost"), won
        game.finished_at = now or datetime.now(UTC)
        result = _settle(session, player, game, today, now)
    session.flush()
    if result is not None and game.mode == "daily":
        when = now or datetime.now(UTC)
        team_event_service.record(
            session, player.user_id, "word", {"won": game.won, "guesses": len(game.guesses)}, str(game.id), when, replaces="started"
        )
        milestones.record_milestones(session, player.user_id, today, when)
    elif game.mode == "daily" and len(game.guesses) == 1:  # the first guess of today's word tells the team they have started
        team_event_service.record(session, player.user_id, "started", {"game": "word"}, str(game.id), now or datetime.now(UTC))
    limit = daily_limit_of(session, player, today) if result is not None else None
    return GameOutcome(_view(session, player, game, today), result, limit)


def buy_hint(session: Session, player: Player, game_id: uuid.UUID, today: int, now: datetime | None = None) -> GameView:
    """Reveals one more letter. Does nothing (and costs nothing) when the game is over or no hint is left."""
    game = _lock_game(session, player, game_id, today)
    guesses, bought = list(game.guesses), list(game.bought)
    if game.status == "in_progress" and len(bought) < MAX_PAID_HINTS:
        index = next_hint_index(game.word, guesses, _shown(game.word, guesses, bought))
        if index is not None:
            game.bought = [*bought, index]
            session.add(GameEvent(game_id=game.id, kind="hint", value=str(index), created_at=now or datetime.now(UTC)))
            session.flush()
    return _view(session, player, game, today)


def _settle(session: Session, player: Player, game: Game, today: int, now: datetime | None) -> FinishResult:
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
    apply_stats(session, locked, old, result.stats, now)
    locked.intro_seen = True
    return result
