"""The daily mini crossword: pure functions with no database, HTTP or clock access.

A puzzle is a 5x5 grid. A player's letters are one 25-character string, row by row: `#` is a block, `.` an empty cell, `A`-`Z`
a letter. Cell numbers (0 to 24) are `row * 5 + col`. The bank is `app/data/crosswords.json`; the puzzle of a day is picked by
its Nepal day number, so every player gets the same one and a new one starts at Nepal midnight.
"""
import json
from dataclasses import dataclass
from functools import cache
from typing import Literal

from app.domain.words import DATA

SIZE = 5
FREE_REVEALS = 3  # letter or word reveals per puzzle; "reveal all" is always allowed
BLOCK = "#"
EMPTY = "."

Direction = Literal["across", "down"]


@dataclass(frozen=True)
class Clue:
    number: int
    row: int
    col: int
    text: str
    length: int


@dataclass(frozen=True)
class Puzzle:
    id: str
    rows: tuple[str, ...]  # the answers, with `#` for blocks
    across: tuple[Clue, ...]
    down: tuple[Clue, ...]

    @property
    def solution(self) -> str:
        return "".join(self.rows)

    def clues(self, direction: Direction) -> tuple[Clue, ...]:
        return self.across if direction == "across" else self.down


def _length(rows: tuple[str, ...], row: int, col: int, direction: Direction) -> int:
    n = 0
    while row < SIZE and col < SIZE and rows[row][col] != BLOCK:
        n += 1
        row, col = (row, col + 1) if direction == "across" else (row + 1, col)
    return n


def puzzle_from_dict(data: dict) -> Puzzle:
    rows = tuple(data["rows"])

    def clues(direction: Direction) -> tuple[Clue, ...]:
        return tuple(
            Clue(c["number"], c["row"], c["col"], c["text"], _length(rows, c["row"], c["col"], direction)) for c in data[direction]
        )

    return Puzzle(data["id"], rows, clues("across"), clues("down"))


@cache
def bank() -> tuple[Puzzle, ...]:
    return tuple(puzzle_from_dict(p) for p in json.loads((DATA / "crosswords.json").read_text())["puzzles"])


def puzzle_for(day: int) -> Puzzle:
    """The puzzle of a Nepal day: the bank in order, round and round."""
    puzzles = bank()
    return puzzles[day % len(puzzles)]


def blank(puzzle: Puzzle) -> str:
    """A player's letters before they type anything."""
    return "".join(BLOCK if ch == BLOCK else EMPTY for ch in puzzle.solution)


def public_view(puzzle: Puzzle) -> dict:
    """What the browser may know about the puzzle before it ends: the shape and the clues, never the answers."""

    def clues(direction: Direction) -> list[dict]:
        return [{"number": c.number, "row": c.row, "col": c.col, "length": c.length, "text": c.text} for c in puzzle.clues(direction)]

    return {"puzzleId": puzzle.id, "layout": blank(puzzle), "across": clues("across"), "down": clues("down")}


def validate_letters(puzzle: Puzzle, letters: str) -> str:
    """The letters in canonical form (upper case), or ValueError saying what is wrong. Blocks must stay blocks."""
    if not isinstance(letters, str) or len(letters) != SIZE * SIZE:
        raise ValueError(f"Send exactly {SIZE * SIZE} characters, one per cell.")
    letters = letters.upper()
    for ch, answer in zip(letters, puzzle.solution):
        if answer == BLOCK:
            if ch != BLOCK:
                raise ValueError("A block cell cannot hold a letter.")
        elif ch != EMPTY and not ("A" <= ch <= "Z"):
            raise ValueError("Cells hold a letter A to Z, or a dot when empty.")
    return letters


def wrong_cells(puzzle: Puzzle, letters: str) -> list[int]:
    """The filled cells whose letter is not the answer. Empty cells are not wrong, just not done."""
    return [i for i, (ch, answer) in enumerate(zip(letters, puzzle.solution)) if answer != BLOCK and ch != EMPTY and ch != answer]


def is_solved(puzzle: Puzzle, letters: str) -> bool:
    return letters == puzzle.solution


def word_cells(puzzle: Puzzle, direction: Direction, number: int) -> list[int]:
    """The cells of one numbered word, or ValueError when the puzzle has no such word."""
    for clue in puzzle.clues(direction):
        if clue.number == number:
            step = 1 if direction == "across" else SIZE
            first = clue.row * SIZE + clue.col
            return [first + k * step for k in range(clue.length)]
    raise ValueError(f"There is no {number} {direction}.")


def _fill(puzzle: Puzzle, letters: str, cells: list[int]) -> tuple[str, list[int]]:
    """Put the right letter in each cell. Returns the new letters and the cells that actually changed."""
    out = list(letters)
    changed = []
    for i in cells:
        if out[i] != puzzle.solution[i]:
            out[i] = puzzle.solution[i]
            changed.append(i)
    return "".join(out), changed


def reveal_letter(puzzle: Puzzle, letters: str, cell: int) -> tuple[str, list[int]]:
    if not isinstance(cell, int) or isinstance(cell, bool) or not 0 <= cell < SIZE * SIZE:
        raise ValueError("Choose a cell from 0 to 24.")
    if puzzle.solution[cell] == BLOCK:
        raise ValueError("A block cell has no letter.")
    return _fill(puzzle, letters, [cell])


def reveal_word(puzzle: Puzzle, letters: str, direction: Direction, number: int) -> tuple[str, list[int]]:
    return _fill(puzzle, letters, word_cells(puzzle, direction, number))


def reveal_all(puzzle: Puzzle, letters: str) -> tuple[str, list[int]]:
    return _fill(puzzle, letters, [i for i, ch in enumerate(puzzle.solution) if ch != BLOCK])
