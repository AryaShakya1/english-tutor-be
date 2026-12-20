"""A player's crossword streak: days solved in a row. Pure: no database, no clock, no HTTP.

Only a solved puzzle counts; a revealed one is simply not in the set, so it breaks the run. The run is counted back from
today, or from yesterday when today is not solved yet, so a streak does not read zero before the day's puzzle is done.
"""


def streak(solved_days: set[int], today: int) -> int:
    day = today if today in solved_days else today - 1
    count = 0
    while day in solved_days:
        count += 1
        day -= 1
    return count


def best_streak(solved_days: set[int]) -> int:
    """The longest run of consecutive solved days ever."""
    best = run = 0
    previous: int | None = None
    for day in sorted(solved_days):
        run = run + 1 if previous is not None and day == previous + 1 else 1
        best = max(best, run)
        previous = day
    return best
