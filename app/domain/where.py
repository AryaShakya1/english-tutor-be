"""The daily "Where am I?": which five countries a day asks, their clues, and what an answer is worth.

A country gives four clues, a hard one first and its capital last. The answer is worth less after each clue, and a wrong
guess brings the next clue. Pure: no database, no clock, no HTTP.
"""
import json
from hashlib import sha256
from math import asin, atan2, cos, degrees, radians, sin, sqrt
from pathlib import Path

from app.domain.world import BY_CODE, Country

POINTS = (100, 75, 50, 25)  # for an answer after one, two, three and four clues
LEVELS = (1, 1, 2, 2, 3)  # how hard each country of the day is
COUNTRIES = len(LEVELS)
DIRECTIONS = ("north", "north-east", "east", "south-east", "south", "south-west", "west", "north-west")

# code -> [level, three clues]. Israel and Palestine are left out: the last clue would be a disputed capital.
_CLUES: dict[str, list] = json.loads((Path(__file__).parent.parent / "data" / "clues.json").read_text(encoding="utf-8"))
# Each level in one fixed mixed order, which the days go through: a country comes back only after all the others.
_ORDER = {
    level: sorted((c for c, row in _CLUES.items() if row[0] == level), key=lambda c: sha256(f"where:{c}".encode()).digest())
    for level in set(LEVELS)
}


def countries_of(day: int) -> list[str]:
    """The five countries of a day, easy ones first. The same for everyone."""
    out = []
    for i, level in enumerate(LEVELS):
        order = _ORDER[level]
        out.append(order[(day * LEVELS.count(level) + i - LEVELS.index(level)) % len(order)])
    return out


def _bare(name: str) -> str:
    return name.removesuffix(" City")


def clues_of(code: str) -> list[str]:
    c = BY_CODE[code]
    last = "My capital has the same name as me." if _bare(c.capital) == _bare(c.name) else f"My capital is {c.capital}."
    return [*_CLUES[code][1:], last]


def way(start: Country, end: Country) -> tuple[int, str]:
    """How far to go from a wrong guess (km, to the nearest 100), and which way, from capital to capital."""
    a, b, d = radians(start.lat), radians(end.lat), radians(end.lng - start.lng)
    km = 6371 * 2 * asin(sqrt(sin((b - a) / 2) ** 2 + cos(a) * cos(b) * sin(d / 2) ** 2))
    angle = degrees(atan2(sin(d) * cos(b), cos(a) * sin(b) - sin(a) * cos(b) * cos(d)))
    return max(1, round(km / 100)) * 100, DIRECTIONS[round((angle + 360) / 45) % 8]
