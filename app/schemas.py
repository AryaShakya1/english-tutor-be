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
    accepted_terms: Any = None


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


class StatsOut(Wire):
    streak: int
    best: int
    last_played_day: int | None
    played: int
    wins: int
    learned: list[str]
    badges: list[str]


class FinishResultOut(Wire):
    stats: StatsOut
    unlocked: list[BadgeOut]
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
    username: str | None  # unique, lower-case; null until the person picks one
    provider: str  # "password" or "google"
    picture: str | None  # the https link of a Google profile picture; null for everyone else
    role: str  # "user" or "super_admin"


class ProfileIn(Wire):
    name: Any = None
    username: Any = None  # null or "" leaves it as it is


class AuthOut(Wire):
    user: UserOut


class VerifyEmailIn(Wire):
    token: Any = None


class ResendIn(Wire):
    email: Any = None


class VerificationPendingOut(Wire):
    verification_required: bool
    email: str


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


class CrosswordEntryOut(Wire):
    """A member's crossword on the board: statuses and counts, never a letter or an answer."""

    streak: int
    status: str | None = None  # daily: solved | revealed | playing | not-played
    free_reveals_used: int | None = None  # daily, finished runs only
    days_solved: int | None = None  # weekly
    days_played: int | None = None
    day_results: list[str | None] | None = None  # weekly: "solved" / "revealed" / null for Monday to Sunday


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
    crossword: CrosswordEntryOut | None = None  # null for the yesterday range
    points: int | None = None  # word + crossword + world + hunt points: today (daily) or the week's total (weekly)
    word_points: int | None = None
    crossword_points: int | None = None
    world_points: int | None = None  # "Where am I?", up to 10 a day
    hunt_points: int | None = None  # the Clue Hunt, up to 10 a day
    hints: int | None = None  # daily: letters bought in a finished word
    days_active: int | None = None  # weekly: days with at least one finished game
    average_points: float | None = None  # weekly: points / days_active, informational; ranking uses total points
    checkin_streak: int | None = None  # weekly, month, alltime: the member's check-in streak


class TeamRankOut(Wire):
    """One team on the cross-team board: a name, a size and totals. Nothing about its members."""

    rank: int
    team_id: uuid.UUID
    name: str
    members: int
    crossword_points: int
    word_points: int
    world_points: int
    hunt_points: int
    points: int
    is_yours: bool


class TeamRankingsOut(Wire):
    range: str
    from_date: date = Field(alias="from")
    to_date: date = Field(alias="to")
    teams: list[TeamRankOut]


class PlayerRankOut(Wire):
    """One player on the global board: display name, photo, streak and totals. Never an email."""

    rank: int
    user_id: uuid.UUID
    name: str
    picture: str | None
    is_you: bool
    streak: int
    crossword_points: int
    word_points: int
    world_points: int
    hunt_points: int
    points: int


class PlayerRankingsOut(Wire):
    range: str
    from_date: date = Field(alias="from")
    to_date: date = Field(alias="to")
    players: list[PlayerRankOut]


class ActivityItemOut(Wire):
    """One line of the team feed: who, what, and how long ago. Counts and results only."""

    id: int
    kind: str  # word | crossword | joined | streak | started
    name: str
    picture: str | None
    is_you: bool
    detail: dict[str, Any]
    age_seconds: int


class ActivityOut(Wire):
    team_id: uuid.UUID
    events: list[ActivityItemOut]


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
    points: int = 0  # the whole team's points in the range
    finished_both: int = 0  # members with a finished word and a finished crossword
    finished_one: int = 0
    finished_none: int = 0


class BoardOut(Wire):
    range: str
    team_id: uuid.UUID
    team_name: str
    from_date: date = Field(alias="from")
    to_date: date = Field(alias="to")
    entries: list[BoardEntryOut]
    summary: BoardSummaryOut


class StreakEntryOut(Wire):
    user_id: uuid.UUID
    name: str
    picture: str | None
    is_you: bool
    rank: int | None  # null at a streak of 0
    streak: int  # current: alive if the game was finished today or yesterday
    best: int


class StreaksOut(Wire):
    team_id: uuid.UUID
    word: list[StreakEntryOut]
    crossword: list[StreakEntryOut]


class WeekDayOut(Wire):
    date: date
    weekday: str
    state: str  # done | today | missed | upcoming


class CheckinOut(Wire):
    personal_streak: int  # days in a row the viewer finished a daily game
    team_streak: int | None  # days in a row any member did; null without a team
    today: date  # the Nepal date the week is built around
    week: list[WeekDayOut]  # Monday to Sunday, the viewer's own days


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
    new_this_week: int
    avg_team_size: float | None
    played_word_today: int
    played_crossword_today: int


class AdminTeamRowOut(Wire):
    id: uuid.UUID
    name: str
    member_count: int
    created_at: datetime
    played_today: int
    last_activity: datetime | None
    captain: str | None
    streak: int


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
    invited_by: str | None
    streak: int
    points: int
    today_word: str
    today_crossword: str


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


class AdminModeSummaryOut(Wire):
    finished: int
    active: int
    average: float | None
    win_rate: float | None
    hints: int


class AdminFeedItemOut(Wire):
    user_id: uuid.UUID
    player: str
    mode: str
    status: str
    guesses: int | None
    seconds: int | None
    hints: int | None
    at: datetime


class AdminActivityOut(Wire):
    word: AdminModeSummaryOut
    crossword: AdminModeSummaryOut
    recent: list[AdminFeedItemOut]


class AdminInviteOut(Wire):
    id: uuid.UUID
    inviter: str
    invited: str | None
    team: str
    kind: str
    status: str
    created_at: datetime


class AdminInvitesOut(Wire):
    invites: list[AdminInviteOut]


class MeOut(Wire):
    user: UserOut
    today: int
    next_daily_at: datetime
    total: int
    stats: StatsOut
    crossword_streak: int = 0  # days the crossword was solved in a row (alive if solved today or yesterday)
    badge_catalog: list[BadgeOut]
    last_mode: str | None
    intro_seen: bool
    has_saved_practice: bool
    resume_mode: str
    daily_limit: DailyLimitOut
    teams: list[TeamOut]
    default_team_id: uuid.UUID | None
    solo_chosen: bool


# --- crossword
class CrosswordSaveIn(Wire):
    puzzle_id: Any = None
    letters: Any = None


class CrosswordCheckIn(Wire):
    puzzle_id: Any = None


class CrosswordHintIn(Wire):
    puzzle_id: Any = None
    mode: Any = None  # "letter", "word" or "all"
    cell: Any = None  # letter: 0 to 24
    direction: Any = None  # word: "across" or "down"
    number: Any = None  # word: the clue number


class CrosswordClueOut(Wire):
    number: int
    row: int
    col: int
    length: int
    text: str


class CrosswordOut(Wire):
    """Today's puzzle for this player. `solution` is null until the puzzle is solved or revealed."""

    puzzle_id: str
    layout: str  # 25 characters: `#` block, `.` open cell
    across: list[CrosswordClueOut]
    down: list[CrosswordClueOut]
    letters: str  # 25 characters: `#` block, `.` empty, A-Z typed or revealed
    hints_used: int
    free_reveals: int  # letter and word reveals left
    status: str  # new, in_progress, solved or revealed
    solution: str | None


class CrosswordCheckOut(CrosswordOut):
    wrong: list[int]  # filled cells (0 to 24) whose letter is not right


class CrosswordHintOut(CrosswordOut):
    revealed: list[int]  # the cells this hint filled



class ExpressionOut(Wire):
    day: int  # the Nepal day number
    date: str  # YYYY-MM-DD
    number: int  # 1 on the first day
    kind: str  # "idiom" or "metaphor"
    phrase: str
    moment: str
    plain: str
    upgraded: str
    meaning: str
    origin: str


class ExpressionsTodayOut(Wire):
    """Today's expression (one idiom or one metaphor, the same for everyone on a Nepal day) and the days before it."""

    today: ExpressionOut
    recent: list[ExpressionOut]


# ---------------------------------------------------------------- the world explorer


class WorldStartIn(Wire):
    mode: Any = None
    region: Any = None


class WorldAnswerIn(Wire):
    id: Any = None
    step: Any = None  # which question this answers, from 0
    answer: Any = None  # a country code, for a capital one of the cities, or null for "I don't know"


class CountryOut(Wire):
    code: str
    name: str
    capital: str
    continent: str
    lat: float  # of the capital
    lng: float
    note: str  # about the capital; often empty
    population: int  # rounded
    area: float  # square kilometres
    money: str
    languages: str
    fact: str
    asks: list[str]  # the ways it can be asked: flag, capital, place
    known: list[str]  # the ones this player last answered correctly


class WorldQuestionOut(Wire):
    kind: str  # flag, capital or place
    code: str
    options: list[str]  # four country codes; empty for place
    cities: list[str]  # capital only: four cities of the country, the choices to show


class WorldResultOut(Wire):
    code: str
    kind: str
    correct: bool


class WorldRoundOut(Wire):
    id: str
    mode: str  # tour, flags, capitals or find
    region: str
    step: int  # questions answered
    total: int
    results: list[WorldResultOut]
    question: WorldQuestionOut | None  # null: the round is over


class WorldOut(Wire):
    countries: list[CountryOut]
    regions: list[str]
    round: WorldRoundOut | None  # an unfinished round


class WorldFeedbackOut(Wire):
    correct: bool
    code: str  # the right answer
    known: list[str]  # what the player knows about it now


class WorldAnswerOut(Wire):
    round: WorldRoundOut
    feedback: WorldFeedbackOut


# ---------------------------------------------------------------- the daily "Where am I?"


class WhereGuessIn(Wire):
    day: Any = None
    at: Any = None  # which country this is about, from 0
    shown: Any = None  # how many clues were on screen
    guess: Any = None  # a country code, or null for the next clue


class WhereMissOut(Wire):
    code: str
    km: int  # from there to the right country, to the nearest 100
    direction: str  # north, north-east, ...


class WhereAnswerOut(Wire):
    code: str
    points: int


class WhereOut(Wire):
    day: int
    total: int  # countries in a day
    worth: list[int]  # points for an answer after one clue, two, three and four
    at: int  # countries answered
    shown: int  # clues on screen for the open one, 1 to 4; 0 when finished
    clues: list[str]
    misses: list[WhereMissOut]  # wrong guesses at the open one
    answers: list[WhereAnswerOut]
    finished: bool
    score: int  # today
    streak: int  # days finished in a row
    best_streak: int
    best_score: int
    total_score: int  # all days together
    next_at: datetime


# ---------------------------------------------------------------- the daily Clue Hunt


class HuntDayIn(Wire):
    day: Any = None


class HuntSearchIn(HuntDayIn):
    place: Any = None  # an index in `places`
    had: Any = None  # wrong searches seen so far


class HuntHintIn(HuntDayIn):
    had: Any = None  # hints seen so far


class HuntNameOut(Wire):
    id: str
    name: str


class HuntPlaceOut(Wire):
    id: str
    name: str
    hall: int


class HuntClueOut(Wire):
    id: int
    place: int  # where it was, an index in `places`
    text: str


class HuntCostsOut(Wire):
    search: int
    hint: int


class HuntEndingOut(Wire):
    who: HuntNameOut  # had the treasure all along
    story: str
    seconds: int


class HuntOut(Wire):
    day: int
    title: str
    intro: str
    treasure: HuntNameOut
    scene: int  # the hall the treasure belongs in
    halls: list[str]
    places: list[HuntPlaceOut]  # everywhere a clue could be
    clues: list[HuntClueOut]  # the ones found, in order; the rest are not told
    total: int  # how many there are; the last is the treasure
    riddle: str | None  # the way to the next clue; null for the first, which lies in the open, and once all are found
    stage: str  # new, explore, solved
    pointed: int | None  # the place with the light on it: the first clue, or one a hint has shown
    wrong_searches: int
    hints: int
    score: int  # what it is worth now; the final score once solved
    costs: HuntCostsOut
    started_at: datetime | None
    ending: HuntEndingOut | None  # null until solved
    streak: int  # days solved in a row
    best_streak: int
    best_score: int
    best_seconds: int | None
    total_score: int
    next_at: datetime
