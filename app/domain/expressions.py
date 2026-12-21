"""The daily expression: pure functions with no database, HTTP or clock access.

Each Nepal day has ONE expression, the same for everyone, alternating idiom and metaphor. Day one, `START_DAY`
(2026-12-21), is an idiom; day two a metaphor; and so on. The bank is `app/data/expressions.json` (`idioms` and
`metaphors`, each a list in order); every kind moves to its next entry each time its turn comes, round and round.
A day before `START_DAY` is day one.
"""
import json
from dataclasses import dataclass
from datetime import date
from functools import cache
from typing import Literal

from app.domain.clock import date_of, day_number_of
from app.domain.words import DATA

START_DAY = day_number_of(date(2026, 12, 21))
FIELDS = ("phrase", "moment", "plain", "upgraded", "meaning", "origin")
RECENT = 3  # earlier days shown next to today's

Kind = Literal["idiom", "metaphor"]
_KEYS: dict[Kind, str] = {"idiom": "idioms", "metaphor": "metaphors"}


@dataclass(frozen=True)
class Entry:
    phrase: str
    moment: str  # the situation that sets the scene
    plain: str  # the sentence said plainly
    upgraded: str  # the same sentence with the expression
    meaning: str
    origin: str


@dataclass(frozen=True)
class Expression:
    day: int  # the Nepal day number
    date: str  # that day as YYYY-MM-DD
    number: int  # 1 on day one, 2 on the next day, ...
    kind: Kind
    phrase: str
    moment: str
    plain: str
    upgraded: str
    meaning: str
    origin: str


@cache
def bank() -> dict[Kind, tuple[Entry, ...]]:
    raw = json.loads((DATA / "expressions.json").read_text())
    result: dict[Kind, tuple[Entry, ...]] = {}
    for kind, key in _KEYS.items():
        items = raw[key]
        if not items:
            raise ValueError(f"expressions.json has no {key}")
        for n, item in enumerate(items, 1):
            for field in FIELDS:
                if not isinstance(item.get(field), str) or not item[field].strip():
                    raise ValueError(f"expressions.json: {key} entry {n} needs a non-empty {field}")
        result[kind] = tuple(Entry(**{f: item[f] for f in FIELDS}) for item in items)
    return result


def for_day(day: int) -> Expression:
    """The expression of a Nepal day."""
    offset = max(day - START_DAY, 0)
    kind: Kind = "idiom" if offset % 2 == 0 else "metaphor"
    entries = bank()[kind]
    entry = entries[(offset // 2) % len(entries)]
    shown = max(day, START_DAY)
    return Expression(day=shown, date=date_of(shown).isoformat(), number=offset + 1, kind=kind, **vars(entry))


def recent(day: int) -> list[Expression]:
    """The days before `day`, newest first, back to day one."""
    first = max(day - RECENT, START_DAY)
    return [for_day(d) for d in range(day - 1, first - 1, -1)]
