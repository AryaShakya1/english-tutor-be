"""The Clue Hunt: one treasure hunt a day, set in four places of Nepal. Pure: no database, no clock, no HTTP.

A treasure is missing. The first clue lies in the open, and each comes with a riddle whose answer is the place where the
next one is hidden, always in another hall (one of the four places). The last riddle leads to the treasure itself.
"""
import json
import random
from pathlib import Path

DATA = Path(__file__).parent.parent / "data"
CASES: list[dict] = json.loads((DATA / "hunt_cases.json").read_text(encoding="utf-8"))
_places = json.loads((DATA / "hunt_places.json").read_text(encoding="utf-8"))
PLACES: list[dict] = _places["places"]  # where a clue can be hidden; where they stand is the frontend's business
HALL_LINES: dict[str, list[str]] = _places["halls"]

HALLS = [("lake", "Phewa Lake"), ("trail", "Ghandruk"), ("patan", "Patan Durbar Square"), ("stupa", "Boudhanath")]
FIGURES = {"photographer": "Photographer", "teacher": "Teacher", "gardener": "Gardener", "guide": "Guide"}
CLUES = 4  # one in each hall; the last is the treasure

START, FLOOR = 500, 50
WRONG_SEARCH, HINT = 10, 25


def mystery_of(day: int) -> dict:
    """The day's whole hunt, answer included. The same for everybody, and the same every time it is asked for."""
    rng = random.Random(f"clue-hunt-{day}")
    case = CASES[day % len(CASES)]
    halls = rng.sample(range(len(HALLS)), CLUES)  # the next clue is always a walk away
    scene = rng.choice([h for h in range(4) if h != halls[-1]])  # where it belongs is not where it is found
    # Never the very thing that is missing: it is not there to be searched.
    open_places = [[i for i, p in enumerate(PLACES) if p["hall"] == key and p.get("not_when") != case["treasure"]] for key, _ in HALLS]
    clues = []
    for i, hall in enumerate(halls):
        place = rng.choice(open_places[hall])
        riddle = f"{rng.choice(PLACES[place]['riddles'])} {rng.choice(HALL_LINES[HALLS[hall][0]])}"
        clues.append({"id": i, "place": place, "riddle": riddle, "text": PLACES[place]["fact"]})
    who = rng.choice(list(FIGURES))
    return {
        "title": case["title"],
        "intro": case["intro"],
        "treasure": case["treasure"],
        "treasure_name": case["name"],
        "scene": scene,
        "clues": clues,
        "who": who,
        "story": case["why"][who],
    }


def score_of(wrong_searches: int, hints: int) -> int:
    """What the hunt is worth now. It falls with each mistake and each hint, never below the floor."""
    return max(FLOOR, START - WRONG_SEARCH * wrong_searches - HINT * hints)
