"""Today's crossword for a player: reading it, saving letters, checking and revealing.

A run is created the first time a player writes (save, check or hint), never by just opening the page. Every call that
changes a run locks its row (SELECT ... FOR UPDATE), so two devices cannot interleave. The solution leaves this module only
once the run is solved or revealed.
"""
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.db.models import CrosswordRun, Player
from app.domain import crossword as cw
from app.services import milestones, team_event_service
from app.services.errors import GameError

DONE = ("solved", "revealed")


def _bad(message: str) -> GameError:
    return GameError("bad-request", message)


def _view(puzzle: cw.Puzzle, run: CrosswordRun | None) -> dict:
    letters = run.letters if run else cw.blank(puzzle)
    status = run.status if run else "in_progress"
    hints_used = run.hints_used if run else 0
    if status == "in_progress" and letters == cw.blank(puzzle) and hints_used == 0:
        status = "new"
    return cw.public_view(puzzle) | {
        "letters": letters,
        "hints_used": hints_used,
        "free_reveals": max(cw.FREE_REVEALS - hints_used, 0),
        "status": status,
        "solution": puzzle.solution if status in DONE else None,
    }


def _run_of(session: Session, player: Player, today: int, *, lock: bool) -> CrosswordRun | None:
    stmt = select(CrosswordRun).where(CrosswordRun.player_id == player.id, CrosswordRun.day == today)
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    return session.execute(stmt).scalar_one_or_none()


def _locked_run(session: Session, player: Player, today: int, puzzle: cw.Puzzle) -> CrosswordRun:
    """The player's run for today, created when missing (two first requests make one row) and locked."""
    session.execute(
        pg_insert(CrosswordRun)
        .values(player_id=player.id, day=today, letters=cw.blank(puzzle))
        .on_conflict_do_nothing(constraint="uq_crossword_runs_player_day")
    )
    run = _run_of(session, player, today, lock=True)
    assert run is not None
    return run


def _same_day(puzzle: cw.Puzzle, puzzle_id: object) -> None:
    if not isinstance(puzzle_id, str) or not puzzle_id:
        raise _bad("Say which puzzle this is.")
    if puzzle_id != puzzle.id:
        raise GameError("puzzle-changed", "A new puzzle has arrived. Open today's puzzle to play it.")


def _open(run: CrosswordRun) -> None:
    if run.status != "in_progress":
        raise _bad("This puzzle is finished.")


def today_view(session: Session, player: Player, today: int) -> dict:
    puzzle = cw.puzzle_for(today)
    return _view(puzzle, _run_of(session, player, today, lock=False))


def _note_started(session: Session, player: Player, puzzle: cw.Puzzle, run: CrosswordRun, before: str, now: datetime) -> None:
    """The first letter in an empty grid tells the team the person has started (one line per run; the finish replaces it)."""
    blank = cw.blank(puzzle)
    if before == blank and run.letters != blank:
        team_event_service.record(session, player.user_id, "started", {"game": "crossword"}, str(run.id), now)


def save(session: Session, player: Player, today: int, puzzle_id: object, letters: object, now: datetime | None = None) -> dict:
    puzzle = cw.puzzle_for(today)
    _same_day(puzzle, puzzle_id)
    try:
        clean = cw.validate_letters(puzzle, letters)  # type: ignore[arg-type]
    except ValueError as e:
        raise _bad(str(e)) from None
    run = _locked_run(session, player, today, puzzle)
    _open(run)
    before = run.letters
    run.letters = clean
    _note_started(session, player, puzzle, run, before, now or datetime.now(UTC))
    return _view(puzzle, run)


def check(session: Session, player: Player, today: int, puzzle_id: object, now: datetime) -> dict:
    puzzle = cw.puzzle_for(today)
    _same_day(puzzle, puzzle_id)
    run = _locked_run(session, player, today, puzzle)
    wrong = cw.wrong_cells(puzzle, run.letters) if run.status == "in_progress" else []
    if run.status == "in_progress" and cw.is_solved(puzzle, run.letters):
        run.status, run.solved_at = "solved", now
        session.flush()
        team_event_service.record(session, player.user_id, "crossword", {"result": "solved"}, str(run.id), now, replaces="started")
        milestones.record_milestones(session, player.user_id, today, now)
    return _view(puzzle, run) | {"wrong": wrong}


def hint(
    session: Session, player: Player, today: int, puzzle_id: object, mode: object, cell: object, direction: object, number: object,
    now: datetime | None = None,
) -> dict:
    puzzle = cw.puzzle_for(today)
    _same_day(puzzle, puzzle_id)
    if mode not in ("letter", "word", "all"):
        raise _bad("Choose letter, word or all.")
    if mode == "word" and direction not in ("across", "down"):
        raise _bad("Choose across or down.")
    run = _locked_run(session, player, today, puzzle)
    _open(run)
    try:
        if mode == "all":
            letters, changed = cw.reveal_all(puzzle, run.letters)
        else:
            if run.hints_used >= cw.FREE_REVEALS:
                raise _bad("No free reveals left. You can still reveal the whole puzzle.")
            if mode == "letter":
                letters, changed = cw.reveal_letter(puzzle, run.letters, cell)  # type: ignore[arg-type]
            else:
                letters, changed = cw.reveal_word(puzzle, run.letters, direction, number)  # type: ignore[arg-type]
    except ValueError as e:
        raise _bad(str(e)) from None
    before = run.letters
    run.letters = letters
    if mode == "all":
        run.status = "revealed"
        when = now or datetime.now(UTC)
        session.flush()
        team_event_service.record(session, player.user_id, "crossword", {"result": "revealed"}, str(run.id), when, replaces="started")
        milestones.record_milestones(session, player.user_id, today, when)
    elif changed:
        run.hints_used += 1  # a reveal that adds nothing is free
        _note_started(session, player, puzzle, run, before, now or datetime.now(UTC))
    return _view(puzzle, run) | {"revealed": changed}
