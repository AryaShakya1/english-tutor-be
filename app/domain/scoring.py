"""Points for one finished daily game, used by the team boards. Pure: no database, no clock, no HTTP.

Word: 10 for a solve, 1 less for each guess after the first and for each bought hint (never below 0); a loss scores 0.
Crossword: 10 for a solve, 2 less for each free reveal used; a puzzle ended with Reveal all scores 0. A game that is
not finished scores 0.
"Where am I?" and the Clue Hunt: the day's score (up to 500) divided by 50, so a perfect day is worth 10 like the other games.
"""

MAX_POINTS = 10
CROSSWORD_REVEAL_COST = 2
WORLD_SCORE_PER_POINT = 50
HUNT_SCORE_PER_POINT = 50


def word_points(won: bool, guesses: int, hints: int = 0) -> int:
    if not won:
        return 0
    return max(0, MAX_POINTS - (guesses - 1) - hints)


def crossword_points(status: str, hints: int = 0) -> int:
    if status != "solved":
        return 0
    return max(0, MAX_POINTS - CROSSWORD_REVEAL_COST * hints)


def world_points(score: int) -> int:
    """Points for a finished "Where am I?" day."""
    return min(MAX_POINTS, score // WORLD_SCORE_PER_POINT)


def hunt_points(score: int) -> int:
    """Points for a solved Clue Hunt."""
    return min(MAX_POINTS, score // HUNT_SCORE_PER_POINT)
