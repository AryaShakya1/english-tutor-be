"""Wire shapes. JSON is camelCase, like the frontend's existing types; Python stays snake_case."""
import uuid
from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel


class Wire(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, from_attributes=True)


# --- requests (loosely typed on purpose: the services produce the player-facing error messages)
class StartGameIn(Wire):
    mode: Any = None
    remember: bool = True  # false on the page's first load, so it does not overwrite the player's last choice


class GuessIn(Wire):
    guess: Any = None


class SignupIn(Wire):
    email: Any = None
    password: Any = None
    name: Any = None


class LoginIn(Wire):
    email: Any = None
    password: Any = None


class GoogleIn(Wire):
    credential: Any = None


# --- responses
class EntryOut(Wire):
    word: str
    syllables: str
    ipa: str
    pos: str
    meaning: str
    example: str
    synonyms: list[str]


class RelationOut(Wire):
    theme: str
    type: str | None  # how this word relates to the daily word; null for the daily word itself
    note: str | None  # one line about that link; null until the daily word is learned
    daily_word: str | None  # null until the daily word is learned
    learned_in_cluster: list[str]  # the related words already learned
    remaining: int  # how many related words are still to learn: a count, never the words


class FinishedEntryOut(EntryOut):
    relation: RelationOut | None = None


class DailyLimitOut(Wire):
    max: int
    used: int
    resets_at: datetime
    words_left_today: int


class LearnedWordOut(EntryOut):
    learned_at: datetime
    relation: RelationOut | None = None


class LearnedOut(Wire):
    range: str
    from_date: date | None = Field(alias="from")  # the first Nepal date of the range; null for "all"
    to_date: date = Field(alias="to")
    count: int
    streak: int
    words: list[LearnedWordOut]


class ClueOut(Wire):
    pos: str
    meaning: str


class RowOut(Wire):
    guess: str
    marks: list[str]


class BadgeOut(Wire):
    id: str
    name: str
    desc: str


class LevelOut(Wire):
    level: int
    name: str
    min: int
    next: int | None
    progress: float


class StatsOut(Wire):
    streak: int
    best: int
    last_played_day: int | None
    played: int
    wins: int
    learned: list[str]
    xp: int
    badges: list[str]


class FinishResultOut(Wire):
    stats: StatsOut
    level: LevelOut
    gained: int
    hint_cost: int
    unlocked: list[BadgeOut]
    level_up: bool
    daily_limit: DailyLimitOut


class GameViewOut(Wire):
    game_id: uuid.UUID
    mode: str
    day: int | None
    clue: ClueOut
    rows: list[RowOut]
    hint: list[str | None]
    bought: list[int]
    can_buy_hint: bool
    done: bool
    won: bool
    entry: FinishedEntryOut | None


class GuessOut(GameViewOut):
    result: FinishResultOut | None = None  # only on the guess that ends the game


class UserOut(Wire):
    id: uuid.UUID
    email: str
    name: str | None
    provider: str  # "password" or "google"
    picture: str | None  # the https link of a Google profile picture; null for everyone else


class AuthOut(Wire):
    user: UserOut


class OkOut(Wire):
    ok: bool


class MeOut(Wire):
    user: UserOut
    today: int
    next_daily_at: datetime
    total: int
    stats: StatsOut
    level: LevelOut
    badge_catalog: list[BadgeOut]
    last_mode: str | None
    intro_seen: bool
    has_saved_practice: bool
    resume_mode: str
    daily_limit: DailyLimitOut
