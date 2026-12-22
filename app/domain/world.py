"""The world explorer's rules: the countries, which ones a round asks, the choices, and what counts as knowing one.

The list is the 193 members of the United Nations and its two observer states. Each country is asked in up to three ways
(`KINDS`): its flag, its capital, and finding it on the map.
"""
import json
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path
from random import Random

KINDS = ("flag", "capital", "place")
MODES: dict[str, tuple[str, ...]] = {"tour": KINDS, "flags": ("flag",), "capitals": ("capital",), "find": ("place",)}
CONTINENTS = ("Africa", "Asia", "Europe", "North America", "South America", "Oceania")
WORLD = "World"
ROUND = 10
REVIEWS = 2  # how many of a round's questions go back to something already known
CHOICES = 4
# Flags nobody could tell apart in a small picture: never offered side by side.
LOOKALIKES = ({"TD", "RO"}, {"ID", "MC"}, {"NL", "LU"})
# Whose capital is disputed: shown with a note, never asked.
NO_CAPITAL_QUESTION = {"IL", "PS"}


@dataclass(frozen=True)
class Country:
    code: str  # ISO 3166 alpha-2
    name: str
    capital: str
    continent: str
    level: int  # 1 well known, 2, 3 hard: the order in which new ones are asked
    lat: float  # of the capital
    lng: float
    note: str  # about the capital; often empty
    population: int  # rounded
    area: float  # square kilometres
    money: str
    languages: str
    fact: str

    @property
    def asks(self) -> tuple[str, ...]:
        return tuple(k for k in KINDS if k != "capital" or self.code not in NO_CAPITAL_QUESTION)


COUNTRIES: tuple[Country, ...] = tuple(
    Country(**c) for c in json.loads((Path(__file__).parent.parent / "data" / "countries.json").read_text(encoding="utf-8"))
)
BY_CODE = {c.code: c for c in COUNTRIES}
# code -> six other cities of that country (towns, islands or districts in the smallest), the one most often taken for the
# capital first. Cities that are a capital in some way too (La Paz, Cape Town, Colombo...) are left out: they would be unfair.
CITIES: dict[str, list[str]] = json.loads((Path(__file__).parent.parent / "data" / "cities.json").read_text(encoding="utf-8"))


def _alike(a: Country, b: Country) -> bool:
    return any({a.code, b.code} == pair for pair in LOOKALIKES)


def choices(country: Country, kind: str, rng: Random) -> list[str]:
    """Four country codes, the right one among them; the others from the same continent."""
    others = [c for c in COUNTRIES if c != country and c.continent == country.continent and kind in c.asks and not _alike(c, country)]
    rng.shuffle(others)
    others.sort(key=lambda c: abs(c.level - country.level))
    picked: list[Country] = []
    for c in others[: CHOICES + 6]:
        if len(picked) < CHOICES - 1 and not any(_alike(c, p) for p in picked):
            picked.append(c)
    codes = [country.code, *(c.code for c in picked)]
    rng.shuffle(codes)
    return codes


def city_choices(country: Country, rng: Random) -> list[str]:
    """Four cities of one country, its capital among them. The most tempting wrong one is always there."""
    first, *rest = CITIES[country.code]
    cities = [country.capital, first, *rng.sample(rest, CHOICES - 2)]
    rng.shuffle(cities)
    return cities


def is_right(item: dict, given: str | None) -> bool:
    """A capital may be answered by its name, or by the country's code (pages from before the cities)."""
    return given == item["code"] or (item["kind"] == "capital" and given == BY_CODE[item["code"]].capital)


def new_round(mode: str, region: str, known: Collection[tuple[str, str]], rng: Random) -> list[dict]:
    """Ten different countries: mostly new ones, the well-known first, and a couple already known to keep them fresh."""
    kinds = [MODES[mode][i % len(MODES[mode])] for i in range(ROUND)]
    pool = [c for c in COUNTRIES if region in (WORLD, c.continent)]
    ease = {c.code: c.level + rng.random() * 1.3 for c in pool}
    review_at = set(rng.sample(range(ROUND), REVIEWS))
    used: set[str] = set()
    items = []
    for i, kind in enumerate(kinds):
        free = sorted((c for c in pool if c.code not in used and kind in c.asks), key=lambda c: ease[c.code])
        new = [c for c in free if (c.code, kind) not in known]
        old = [c for c in free if (c.code, kind) in known]
        country = rng.choice(old) if old and (i in review_at or not new) else new[0]
        used.add(country.code)
        items.append({"kind": kind, "code": country.code, "options": [] if kind == "place" else choices(country, kind, rng), "cities": city_choices(country, rng) if kind == "capital" else []})
    return items
