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
    role: str  # "user" or "super_admin"


class AuthOut(Wire):
    user: UserOut


class OkOut(Wire):
    ok: bool


class TeamOut(Wire):
    id: uuid.UUID
    name: str
    is_creator: bool
    is_default: bool
    member_count: int
    max_members: int  # the server's cap, so the browser prints it rather than knowing it


class TeamsOut(Wire):
    teams: list[TeamOut]


class InviteOut(Wire):
    invite_id: uuid.UUID
    code: str  # shown once, as K7M-4QX
    expires_at: datetime
    expires_in_seconds: int  # by the SERVER's clock, so the countdown does not depend on the browser's clock


class EmailInviteOut(Wire):
    invite_id: uuid.UUID
    email: str
    expires_at: datetime  # by the server's clock; the link itself is only ever in the email
    expires_in_seconds: int  # time left by the server's clock, so the page never needs its own
    sent_by: str  # who sent it: the sender's name, else the neutral "Player 1a2b" teammates see on the board. Never an email address


class EmailInvitesOut(Wire):
    invites: list[EmailInviteOut]


class InvitePreviewOut(Wire):
    team_name: str
    inviter_name: str | None
    member_count: int
    max_members: int
    expires_at: datetime
    expires_in_seconds: int  # by the SERVER's clock, so the page's wording does not depend on the browser's clock


class BoardEntryOut(Wire):
    user_id: uuid.UUID
    name: str
    is_you: bool
    is_creator: bool
    rank: int | None
    status: str | None = None
    won: bool | None = None
    guesses: int | None = None
    finished_at: datetime | None = None
    days_solved: int | None = None
    days_played: int | None = None
    total_guesses: int | None = None
    last_solved_at: datetime | None = None
    picture: str | None = None
    marks: list[list[str]] | None = None  # daily: colours of each guess row; null until you have finished today's word yourself
    day_results: list[str | None] | None = None  # weekly: "won" / "lost" / null for Monday to Sunday


class DayStatOut(Wire):
    date: date
    solved: int
    played: int


class BoardSummaryOut(Wire):
    members: int
    played: int
    solved: int
    average_guesses: float | None = None
    distribution: list[int] | None = None  # daily: solved in 1..6 guesses, then not solved
    days: list[DayStatOut] | None = None  # weekly: Monday to Sunday


class BoardOut(Wire):
    range: str
    team_id: uuid.UUID
    team_name: str
    from_date: date = Field(alias="from")
    to_date: date = Field(alias="to")
    entries: list[BoardEntryOut]
    summary: BoardSummaryOut


class CreateTeamIn(Wire):
    name: Any = None


class JoinTeamIn(Wire):
    code: Any = None


class EmailInviteIn(Wire):
    email: Any = None


class DefaultTeamIn(Wire):
    team_id: Any = None


class AdminOverviewOut(Wire):
    total_users: int
    logged_in_today: int
    logged_in_7_days: int
    total_teams: int
    played_today: int


class AdminTeamRowOut(Wire):
    id: uuid.UUID
    name: str
    member_count: int
    created_at: datetime
    played_today: int
    last_activity: datetime | None


class AdminTeamsOut(Wire):
    teams: list[AdminTeamRowOut]


class AdminMemberOut(Wire):
    user_id: uuid.UUID
    email: str
    name: str | None
    role: str
    joined_at: datetime
    played_today: bool
    last_login_at: datetime | None


class AdminTeamOut(Wire):
    id: uuid.UUID
    name: str
    created_at: datetime
    member_count: int
    played_today: int
    average_guesses: float | None  # across solved daily games of current members since they joined
    solve_rate: float | None  # solved / finished daily games, 0..1
    last_activity: datetime | None
    members: list[AdminMemberOut]


class AdminGameOut(Wire):
    game_id: uuid.UUID
    mode: str
    day: int | None
    word: str
    guesses: list[str]
    status: str
    won: bool
    started_at: datetime
    finished_at: datetime | None


class AdminHistoryOut(Wire):
    user_id: uuid.UUID
    email: str
    games: list[AdminGameOut]


class AdminPlayerOut(Wire):
    user_id: uuid.UUID
    email: str
    name: str | None
    teams: list[str]  # empty: plays solo
    games_played: int
    last_played_at: datetime | None
    last_login_at: datetime | None


class AdminPlayersOut(Wire):
    players: list[AdminPlayerOut]
    next_cursor: str | None


class AdminStepOut(Wire):
    kind: str  # "guess" or "hint"
    value: str
    marks: list[str] | None
    seconds_since_previous: int


class AdminPlayerGameOut(Wire):
    game_id: uuid.UUID
    mode: str
    day: int | None
    word: str
    status: str
    won: bool
    started_at: datetime
    finished_at: datetime | None
    timed: bool
    total_seconds: int | None
    guesses: list[str]
    steps: list[AdminStepOut]


class AdminPlayerGamesOut(Wire):
    user_id: uuid.UUID
    email: str
    name: str | None
    games: list[AdminPlayerGameOut]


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
    teams: list[TeamOut]
    default_team_id: uuid.UUID | None
    solo_chosen: bool
