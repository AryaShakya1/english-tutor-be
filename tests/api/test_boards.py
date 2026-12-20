"""The daily and weekly boards (TC-L03, TC-L04) and what teammates may see."""
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.db.models import CrosswordRun
from app.db.session import get_engine
from app.domain.clock import next_daily_at, npt_day_number
from app.domain.words import cluster_for_day
from tests.api.conftest import DAILY_WORD, TODAY, guess, hint, start, wrong_words
from tests.api.test_teams import invite, join, make_team
from tests.conftest import sign_in_new_user


def play(client, person, *, wrong=0, win=True, answer=DAILY_WORD):
    """The person plays the daily word: `wrong` misses first, then the answer if `win`."""
    game = start(client, person.headers)
    assert game.status_code == 200, game.text
    game = game.json()["gameId"]
    for word in wrong_words(answer, wrong):
        guess(client, person.headers, game, word)
    if win:
        guess(client, person.headers, game, answer)
    return game


def team_of(client, creator, *names):
    team_id = make_team(client, creator.headers)
    people = []
    for name in names:
        person = sign_in_new_user(name=name)
        assert join(client, person.headers, invite(client, creator.headers, team_id).json()["code"]).status_code == 200
        people.append(person)
    return team_id, people


def board(client, who, team_id, range_name="daily"):
    res = client.get(f"/api/teams/{team_id}/leaderboard?range={range_name}", headers=who.headers)
    assert res.status_code == 200, res.text
    return res.json()


def test_daily_board_ranks_finished_players_and_lists_the_rest(client, clock):  # TC-L03
    owner = sign_in_new_user(name="Owner")
    team_id, (ann, bob, cy, dee) = team_of(client, owner, "Ann", "Bob", "Cy", "Dee")
    play(client, bob, wrong=2)            # solved in 3
    clock.set(clock.now().replace(minute=5))
    play(client, ann, wrong=1)            # solved in 2: first
    play(client, cy, wrong=0, win=False)  # started, not finished
    body = board(client, owner, team_id)
    assert body["range"] == "daily" and body["teamName"] == "Study Group"
    rows = [(e["name"], e["rank"], e["status"], e["guesses"], e["won"]) for e in body["entries"]]
    assert rows == [
        ("Ann", 1, "finished", 2, True),
        ("Bob", 2, "finished", 3, True),
        ("Cy", None, "playing", None, None),
        ("Dee", None, "not-played", None, None),
        ("Owner", None, "not-played", None, None),
    ]
    assert [e["isYou"] for e in body["entries"]] == [False, False, False, False, True]
    assert [e["isCreator"] for e in body["entries"]] == [False, False, False, False, True]


def test_equal_points_share_a_rank_whoever_finished_first(client, clock):  # TC-005
    owner = sign_in_new_user(name="Owner")
    team_id, (ann, bob) = team_of(client, owner, "Ann", "Bob")
    clock.set(datetime(2026, 12, 2, 7, 0, tzinfo=UTC))
    play(client, bob, wrong=1)
    clock.set(datetime(2026, 12, 2, 8, 0, tzinfo=UTC))
    play(client, ann, wrong=1)
    rows = [(e["name"], e["rank"], e["points"]) for e in board(client, owner, team_id)["entries"][:2]]
    assert rows == [("Ann", 1, 9), ("Bob", 1, 9)]  # the same points: the same rank, listed by name


def test_teammates_never_see_the_word_or_guesses(client):  # TC-L03
    owner = sign_in_new_user(name="Owner")
    team_id, (ann, bob) = team_of(client, owner, "Ann", "Bob")
    play(client, ann, wrong=1)
    play(client, bob, wrong=0, win=False)
    for who in (owner, bob, ann):
        for range_name in ("daily", "weekly"):
            res = client.get(f"/api/teams/{team_id}/leaderboard?range={range_name}", headers=who.headers)
            assert DAILY_WORD not in res.text.lower()
            for word in wrong_words(DAILY_WORD, 1):
                assert word not in res.text.lower()
    keys = {k for e in board(client, owner, team_id)["entries"] for k in e}
    assert "guessesList" not in keys and "word" not in keys and "rows" not in keys


def test_someone_without_a_name_shows_as_a_neutral_player_never_any_part_of_their_email(client):
    owner = sign_in_new_user(name="Owner")
    team_id = make_team(client, owner.headers)
    nameless = sign_in_new_user(email="kiran.rai@example.com")
    join(client, nameless.headers, invite(client, owner.headers, team_id).json()["code"])
    body = client.get(f"/api/teams/{team_id}/leaderboard", headers=owner.headers)
    assert "kiran" not in body.text and "example.com" not in body.text
    assert f"Player {str(nameless.user_id)[:4]}" in [e["name"] for e in body.json()["entries"]]


def test_a_person_in_two_teams_appears_in_both(client):
    owner = sign_in_new_user(name="Owner")
    first, (ann,) = team_of(client, owner, "Ann")
    other = sign_in_new_user(name="Other")
    second = make_team(client, other.headers, "Second team")
    join(client, ann.headers, invite(client, other.headers, second).json()["code"])
    play(client, ann)
    assert board(client, owner, first)["entries"][0]["name"] == "Ann"
    assert board(client, other, second)["entries"][0]["name"] == "Ann"


def test_bad_range_is_a_bad_request(client, headers):
    team_id = make_team(client, headers)
    assert client.get(f"/api/teams/{team_id}/leaderboard?range=monthly", headers=headers).status_code == 400


def test_weekly_board_counts_this_weeks_games_and_ranks_by_days_solved(client, clock):  # TC-L04
    # 2026-12-02 is a Wednesday. Monday 12-07 is a week later.
    owner = sign_in_new_user(name="Owner")
    team_id, (ann, bob) = team_of(client, owner, "Ann", "Bob")
    play(client, ann, wrong=2)                       # Wednesday: Ann solved in 3
    play(client, bob, wrong=0)                       # Wednesday: Bob solved in 1
    body = board(client, owner, team_id, "weekly")
    assert body["from"] == "2026-11-30" and body["to"] == "2026-12-06"  # Monday to Sunday
    rows = [(e["name"], e["rank"], e["daysSolved"], e["daysPlayed"], e["totalGuesses"]) for e in body["entries"]]
    assert rows == [("Bob", 1, 1, 1, 1), ("Ann", 2, 1, 1, 3), ("Owner", None, 0, 0, 0)]


def test_the_week_rolls_over_at_monday_midnight_nepal_time(client, clock):  # TC-L04
    owner = sign_in_new_user(name="Owner")
    team_id, (ann,) = team_of(client, owner, "Ann")
    sunday_end = datetime(2026, 12, 6, 18, 0, tzinfo=UTC)  # 23:45 Sunday in Nepal
    clock.set(sunday_end)
    play(client, ann, answer=cluster_for_day(npt_day_number(sunday_end)).daily.word)
    assert board(client, owner, team_id, "weekly")["entries"][0]["daysSolved"] == 1
    clock.set(next_daily_at(TODAY + 4))  # Monday 00:00 in Nepal
    body = board(client, owner, team_id, "weekly")
    assert body["from"] == "2026-12-07" and body["entries"][0]["daysSolved"] == 0


def test_games_before_a_person_joined_do_not_count_that_week(client, clock):  # TC-L04
    owner = sign_in_new_user(name="Owner")
    team_id = make_team(client, owner.headers)
    late = sign_in_new_user(name="Late")
    play(client, late)  # Wednesday, before joining
    clock.set(datetime(2026, 12, 4, 6, 0, tzinfo=UTC))  # Friday
    join(client, late.headers, invite(client, owner.headers, team_id).json()["code"])
    row = next(e for e in board(client, owner, team_id, "weekly")["entries"] if e["name"] == "Late")
    assert row["daysPlayed"] == 0 and row["rank"] is None


def test_old_games_without_a_finish_time_still_rank(client, engine):
    owner = sign_in_new_user(name="Owner")
    team_id, (ann, bob) = team_of(client, owner, "Ann", "Bob")
    play(client, ann, wrong=1)
    play(client, bob, wrong=1)
    with engine.begin() as conn:
        conn.execute(text("UPDATE games SET finished_at = NULL WHERE player_id = :p"), {"p": str(ann.player_id)})
    assert [(e["name"], e["rank"]) for e in board(client, owner, team_id)["entries"][:2]] == [("Ann", 1), ("Bob", 1)]


# ---------------------------------------------------------------- grids, pictures and summaries (the motivating dashboard)


def entry(body, name):
    return next(e for e in body["entries"] if e["name"] == name)


def test_yesterdays_board_ranks_yesterdays_games_and_carries_no_grids(client, clock):
    owner = sign_in_new_user(name="Owner")
    team_id, (ann, bob) = team_of(client, owner, "Ann", "Bob")
    play(client, ann, wrong=2)
    play(client, bob, wrong=0)
    clock.set(next_daily_at(TODAY))  # the next day in Nepal
    body = board(client, owner, team_id, "yesterday")
    assert body["from"] == body["to"] == "2026-12-02"
    assert [(e["name"], e["rank"], e["guesses"]) for e in body["entries"][:2]] == [("Bob", 1, 1), ("Ann", 2, 3)]
    assert all(e["marks"] is None for e in body["entries"])
    assert all(e["status"] == "not-played" for e in board(client, owner, team_id)["entries"])  # today is a fresh board


def test_a_teammates_grid_is_sent_only_after_you_have_finished_today(client):
    owner = sign_in_new_user(name="Owner")
    team_id, (ann,) = team_of(client, owner, "Ann")
    play(client, ann, wrong=2)  # Ann finishes in 3
    before = entry(board(client, owner, team_id), "Ann")
    assert before["status"] == "finished" and before["guesses"] == 3 and before["marks"] is None  # Owner has not played
    assert entry(board(client, ann, team_id), "Ann")["marks"] is not None  # your own grid is always yours
    start(client, owner.headers)  # started is not finished
    assert entry(board(client, owner, team_id), "Ann")["marks"] is None
    play(client, owner)  # finishes (same game, wins)
    marks = entry(board(client, owner, team_id), "Ann")["marks"]
    assert len(marks) == 3 and all(len(row) == 5 for row in marks)
    assert marks[-1] == ["hit"] * 5 and {m for row in marks for m in row} <= {"hit", "near", "miss"}


def test_the_grid_has_colours_never_letters(client):
    owner = sign_in_new_user(name="Owner")
    team_id, (ann,) = team_of(client, owner, "Ann")
    play(client, ann, wrong=1)
    play(client, owner)
    res = client.get(f"/api/teams/{team_id}/leaderboard", headers=owner.headers)
    assert DAILY_WORD not in res.text.lower()
    for word in wrong_words(DAILY_WORD, 1):
        assert word not in res.text.lower()


def test_pictures_are_passed_on_and_missing_ones_are_null(client):
    owner = sign_in_new_user(name="Owner", picture="https://lh3.googleusercontent.com/a/x=s96-c")
    team_id, (ann,) = team_of(client, owner, "Ann")
    for kind in ("daily", "weekly"):
        body = board(client, owner, team_id, kind)
        assert entry(body, "Owner")["picture"] == "https://lh3.googleusercontent.com/a/x=s96-c"
        assert entry(body, "Ann")["picture"] is None


def test_the_daily_summary_counts_the_team_and_the_guess_distribution(client):
    owner = sign_in_new_user(name="Owner")
    team_id, (ann, bob, cy) = team_of(client, owner, "Ann", "Bob", "Cy")
    play(client, ann, wrong=0)            # 1 guess
    play(client, bob, wrong=2)            # 3 guesses
    play(client, cy, wrong=6, win=False)  # not solved
    s = board(client, owner, team_id)["summary"]
    assert (s["members"], s["played"], s["solved"], s["averageGuesses"]) == (4, 3, 2, 2.0)
    assert s["distribution"] == [1, 0, 1, 0, 0, 0, 1] and s["days"] is None


def test_the_weekly_summary_has_seven_days_and_each_member_a_week_strip(client):
    owner = sign_in_new_user(name="Owner")
    team_id, (ann, bob) = team_of(client, owner, "Ann", "Bob")
    play(client, ann)
    play(client, bob, wrong=6, win=False)
    body = board(client, owner, team_id, "weekly")
    days = body["summary"]["days"]
    assert [d["date"] for d in days] == ["2026-11-30", "2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04", "2026-12-05", "2026-12-06"]
    assert days[2] == {"date": "2026-12-02", "solved": 1, "played": 2}  # Wednesday
    assert sum(d["played"] for d in days) == 2 and body["summary"]["distribution"] is None
    assert entry(body, "Ann")["dayResults"] == [None, None, "won", None, None, None, None]
    assert entry(body, "Bob")["dayResults"] == [None, None, "lost", None, None, None, None]
    assert entry(body, "Owner")["dayResults"] == [None] * 7


# ---------------------------------------------------------------- the crossword beside the word (team-stats)


def crossword_run(person, *, day=TODAY, status="solved", hints=0):
    """Writes one crossword run straight to the database (the crossword's own tests cover how a run is made)."""
    with Session(get_engine()) as s:
        s.add(CrosswordRun(player_id=person.player_id, day=day, letters="." * 25, hints_used=hints, status=status))
        s.commit()


def cw(body, name):
    return entry(body, name)["crossword"]


def test_the_daily_crossword_status_of_each_member(client):  # TC-001
    owner = sign_in_new_user(name="Owner")
    team_id, (ann, bob, cy) = team_of(client, owner, "Ann", "Bob", "Cy")
    crossword_run(ann, status="solved")
    crossword_run(bob, status="revealed")
    crossword_run(cy, status="in_progress")
    body = board(client, owner, team_id)
    assert [cw(body, n)["status"] for n in ("Ann", "Bob", "Cy", "Owner")] == ["solved", "revealed", "playing", "not-played"]


def test_a_run_from_another_day_is_not_todays_crossword(client):  # TC-002
    owner = sign_in_new_user(name="Owner")
    team_id, (ann,) = team_of(client, owner, "Ann")
    crossword_run(ann, day=TODAY - 1, status="solved")
    c = cw(board(client, owner, team_id), "Ann")
    assert c["status"] == "not-played" and c["streak"] == 1


def test_free_reveals_are_sent_only_for_finished_runs(client):  # TC-003
    owner = sign_in_new_user(name="Owner")
    team_id, (ann, bob) = team_of(client, owner, "Ann", "Bob")
    crossword_run(ann, status="solved", hints=2)
    crossword_run(bob, status="in_progress", hints=1)
    body = board(client, owner, team_id)
    assert [cw(body, n)["freeRevealsUsed"] for n in ("Ann", "Bob", "Owner")] == [2, None, None]


def test_a_revealed_day_breaks_the_streak(client):  # TC-007
    owner = sign_in_new_user(name="Owner")
    team_id, (ann,) = team_of(client, owner, "Ann")
    crossword_run(ann, day=TODAY - 2, status="solved")
    crossword_run(ann, day=TODAY - 1, status="revealed")
    crossword_run(ann, day=TODAY, status="solved")
    assert cw(board(client, owner, team_id), "Ann")["streak"] == 1


def test_the_streak_counts_days_before_joining_the_team(client):  # TC-008
    owner = sign_in_new_user(name="Owner")
    team_id, (ann,) = team_of(client, owner, "Ann")
    for d in range(TODAY - 5, TODAY + 1):
        crossword_run(ann, day=d, status="solved")
    assert cw(board(client, owner, team_id), "Ann")["streak"] == 6
    weekly = cw(board(client, owner, team_id, "weekly"), "Ann")
    assert weekly["streak"] == 6
    assert weekly["dayResults"] == [None, None, "solved", None, None, None, None]  # only days since joining show


def test_the_daily_summary_counts_who_finished_both_games_and_the_points(client):  # TC-009
    owner = sign_in_new_user(name="Owner")
    team_id, (ann, bob) = team_of(client, owner, "Ann", "Bob")
    s = board(client, owner, team_id)["summary"]
    assert (s["points"], s["finishedBoth"], s["finishedOne"], s["finishedNone"]) == (0, 0, 0, 3)
    assert "crossword" not in s
    play(client, ann)                         # 10
    crossword_run(ann, status="solved")       # 10
    crossword_run(bob, status="revealed")     # 0, but finished
    s = board(client, owner, team_id)["summary"]
    assert (s["points"], s["finishedBoth"], s["finishedOne"], s["finishedNone"]) == (20, 1, 1, 1)


def test_the_weekly_crossword_respects_the_join_day(client, clock):  # TC-010
    owner = sign_in_new_user(name="Owner")
    team_id, (ann,) = team_of(client, owner, "Ann")  # joined on Wednesday
    crossword_run(ann, day=TODAY - 1, status="solved")  # Tuesday, before joining
    crossword_run(ann, day=TODAY, status="solved")
    crossword_run(ann, day=TODAY + 1, status="revealed")  # Thursday
    clock.set(datetime(2026, 12, 4, 6, 0, tzinfo=UTC))  # Friday
    c = cw(board(client, owner, team_id, "weekly"), "Ann")
    assert c["dayResults"] == [None, None, "solved", "revealed", None, None, None]
    assert (c["daysSolved"], c["daysPlayed"], c["status"], c["freeRevealsUsed"]) == (1, 2, None, None)


def test_a_member_with_no_crossword_runs_has_an_empty_week(client):  # TC-011
    owner = sign_in_new_user(name="Owner")
    team_id, _ = team_of(client, owner, "Ann")
    assert cw(board(client, owner, team_id, "weekly"), "Ann") == {
        "streak": 0, "status": None, "freeRevealsUsed": None, "daysSolved": 0, "daysPlayed": 0, "dayResults": [None] * 7,
    }


def test_the_weekly_summary_adds_both_games_over_the_week(client, clock):  # TC-009
    owner = sign_in_new_user(name="Owner")
    team_id, (ann, bob) = team_of(client, owner, "Ann", "Bob")
    play(client, ann, wrong=2)                # Wednesday: 8
    crossword_run(ann, status="solved")       # 10
    crossword_run(bob, status="revealed")     # 0
    clock.set(datetime(2026, 12, 4, 6, 0, tzinfo=UTC))
    s = board(client, owner, team_id, "weekly")["summary"]
    assert (s["points"], s["finishedBoth"], s["finishedOne"], s["finishedNone"]) == (18, 1, 1, 1)
    assert len(s["days"]) == 7 and s["days"][0]["date"] == "2026-11-30"


def test_teammates_see_no_letters_or_answers_of_the_crossword(client):  # TC-013
    from app.domain.crossword import puzzle_for

    owner = sign_in_new_user(name="Owner")
    team_id, (ann,) = team_of(client, owner, "Ann")
    crossword_run(ann, status="solved")
    with Session(get_engine()) as db:
        run_id = str(db.scalar(select(CrosswordRun.id)))
    answers = [r.lower() for r in puzzle_for(TODAY).rows if "#" not in r]  # the full-row words
    answers.append(puzzle_for(TODAY).solution.lower())
    for kind in ("daily", "weekly"):
        res = client.get(f"/api/teams/{team_id}/leaderboard?range={kind}", headers=owner.headers)
        assert not any(a in res.text.lower() for a in answers) and run_id not in res.text
        assert set(res.json()["entries"][0]["crossword"]) == {
            "streak", "status", "freeRevealsUsed", "daysSolved", "daysPlayed", "dayResults",
        }


def test_a_crossword_only_player_is_ranked(client):  # TC-006
    owner = sign_in_new_user(name="Owner")
    team_id, (ann, bob) = team_of(client, owner, "Ann", "Bob")
    play(client, ann, wrong=1)                # 9
    crossword_run(bob, status="solved")       # 10
    body = board(client, owner, team_id)
    assert [(e["name"], e["rank"], e["wordPoints"], e["crosswordPoints"]) for e in body["entries"]] == [
        ("Bob", 1, 0, 10), ("Ann", 2, 9, 0), ("Owner", None, 0, 0),
    ]


def test_the_yesterday_board_has_no_crossword_block(client):  # TC-015
    owner = sign_in_new_user(name="Owner")
    team_id, (ann,) = team_of(client, owner, "Ann")
    crossword_run(ann, status="solved")
    body = board(client, owner, team_id, "yesterday")
    assert all(e["crossword"] is None for e in body["entries"])


def test_a_non_member_still_cannot_read_the_board(client):  # TC-016
    owner = sign_in_new_user(name="Owner")
    team_id, _ = team_of(client, owner, "Ann")
    stranger = sign_in_new_user(name="Stranger")
    res = client.get(f"/api/teams/{team_id}/leaderboard?range=daily", headers=stranger.headers)
    assert res.status_code == 404 and res.json()["error"] == "unknown-team"
    assert client.get(f"/api/teams/{team_id}/leaderboard?range=daily").status_code == 401


# ---------------------------------------------------------------- points, ranks and the weekly average (streak-board)


def at_day(clock, day):
    """Moves the clock to the morning of Nepal day `day` and returns that day's word."""
    clock.set(next_daily_at(day - 1) + timedelta(hours=6))
    return cluster_for_day(day).daily.word


def test_an_unfinished_game_scores_nothing_and_stays_unranked(client):  # TC-003
    owner = sign_in_new_user(name="Owner")
    team_id, (ann,) = team_of(client, owner, "Ann")
    assert start(client, ann.headers).status_code == 200  # a word started, not finished
    crossword_run(ann, status="in_progress", hints=1)
    e = entry(board(client, owner, team_id), "Ann")
    assert (e["status"], e["crossword"]["status"]) == ("playing", "playing")
    assert (e["points"], e["wordPoints"], e["crosswordPoints"], e["rank"]) == (0, 0, 0, None)


def test_the_daily_total_adds_both_games_and_ranks_by_it(client):  # TC-004
    owner = sign_in_new_user(name="Owner")
    team_id, (ann, bob) = team_of(client, owner, "Ann", "Bob")
    play(client, ann, wrong=2)                           # solved in 3: 8
    crossword_run(ann, status="solved", hints=1)         # 8
    play(client, bob)                                    # solved in 1: 10
    rows = [(e["name"], e["rank"], e["points"], e["wordPoints"], e["crosswordPoints"]) for e in board(client, owner, team_id)["entries"]]
    assert rows == [("Ann", 1, 16, 8, 8), ("Bob", 2, 10, 10, 0), ("Owner", None, 0, 0, 0)]


def test_a_bought_hint_takes_a_point_off_the_word(client):  # FR-1
    owner = sign_in_new_user(name="Owner")
    team_id, (ann,) = team_of(client, owner, "Ann")
    game = start(client, ann.headers).json()["gameId"]
    assert hint(client, ann.headers, game).status_code == 200
    guess(client, ann.headers, game, DAILY_WORD)
    assert entry(board(client, owner, team_id), "Ann")["wordPoints"] == 9  # 10 for one guess, minus 1 for the hint
    assert entry(board(client, owner, team_id), "Ann")["hints"] == 1  # a count only, never which letter


def test_the_weekly_total_counts_only_days_since_joining(client, clock):  # TC-007
    owner = sign_in_new_user(name="Owner")
    team_id = make_team(client, owner.headers)
    late = sign_in_new_user(name="Late")
    play(client, late)                                   # Wednesday, before joining
    crossword_run(late, status="solved")
    friday = TODAY + 2
    word = at_day(clock, friday)
    join(client, late.headers, invite(client, owner.headers, team_id).json()["code"])
    play(client, late, answer=word)                      # Friday: 10
    crossword_run(late, day=friday, status="solved")     # 10
    e = entry(board(client, owner, team_id, "weekly"), "Late")
    assert (e["points"], e["wordPoints"], e["crosswordPoints"], e["daysActive"], e["averagePoints"]) == (20, 10, 10, 1, 20.0)


def test_the_weekly_board_ranks_by_the_average_per_day_played(client, clock):  # TC-008
    owner = sign_in_new_user(name="Owner")
    team_id, (ann, bob, cy) = team_of(client, owner, "Ann", "Bob", "Cy")
    for day in (TODAY, TODAY + 1, TODAY + 2):            # Ann: 10 on each of three days
        play(client, ann, answer=at_day(clock, day))
    play(client, bob, wrong=2, answer=at_day(clock, TODAY + 2))   # Bob, Friday only: 8 + 8 = 16
    crossword_run(bob, day=TODAY + 2, status="solved", hints=1)
    play(client, cy, wrong=2, answer=at_day(clock, TODAY + 2))    # Cy: the same 8 + 8 on Friday
    crossword_run(cy, day=TODAY + 2, status="solved", hints=1)
    body = board(client, owner, team_id, "weekly")
    rows = [(e["name"], e["rank"], e["points"], e["daysActive"], e["averagePoints"]) for e in body["entries"]]
    assert rows == [("Bob", 1, 16, 1, 16.0), ("Cy", 1, 16, 1, 16.0), ("Ann", 2, 30, 3, 10.0), ("Owner", None, 0, 0, None)]


# ---------------------------------------------------------------- month, all time and the check-in streak (TC-019, TC-020)


def test_month_and_all_time_count_the_right_days_from_the_join_day(client):  # TC-019
    from tests.api.test_checkin import add_game, joined_on
    owner = sign_in_new_user(name="Owner")
    team_id, (ann,) = team_of(client, owner, "Ann")
    joined_on(team_id, ann, TODAY - 10)
    for offset in (0, 1, 3, 12):  # today, yesterday, a day in the previous month, and a day before Ann joined
        add_game(ann, TODAY - offset)
    def played(range_name):
        entry = next(e for e in board(client, owner, team_id, range_name)["entries"] if e["name"] == "Ann")
        return entry["daysPlayed"]
    assert played("weekly") == 2 and played("month") == 2 and played("alltime") == 3
    month = board(client, owner, team_id, "month")
    assert month["range"] == "month" and month["from"] == "2026-12-01" and month["to"] == "2026-12-31"
    assert month["summary"]["days"] is None and all(e["dayResults"] is None for e in month["entries"])
    alltime = board(client, owner, team_id, "alltime")
    assert alltime["from"] == "1970-01-01" and alltime["summary"]["days"] is None
    assert len(board(client, owner, team_id, "weekly")["summary"]["days"]) == 7  # the week keeps its seven days


def test_an_unknown_range_is_refused(client):  # TC-019
    owner = sign_in_new_user(name="Owner")
    team_id = make_team(client, owner.headers)
    res = client.get(f"/api/teams/{team_id}/leaderboard?range=year", headers=owner.headers)
    assert res.status_code == 400 and res.json()["error"] == "bad-request"


def test_boards_carry_the_check_in_streak_except_yesterdays(client):  # TC-020 (and TC-004 of rank-today: today's board has it)
    from tests.api.test_checkin import add_game, joined_on
    owner = sign_in_new_user(name="Owner")
    team_id, (ann,) = team_of(client, owner, "Ann")
    joined_on(team_id, ann, TODAY - 60)
    for back in (1, 2, 3):
        add_game(ann, TODAY - back)
    crossword_run(ann, day=TODAY - 4, status="solved")  # a crossword day counts too
    add_game(ann, TODAY, mode="practice")  # a practice word does not
    def streak_of(range_name):
        return next(e for e in board(client, owner, team_id, range_name)["entries"] if e["name"] == "Ann")["checkinStreak"]
    assert [streak_of(r) for r in ("weekly", "month", "alltime")] == [4, 4, 4]
    assert streak_of("daily") == 4 and streak_of("yesterday") is None
    sign_in = sign_in_new_user(name="Never Played")
    assert join(client, sign_in.headers, invite(client, owner.headers, team_id).json()["code"]).status_code == 200
    never = next(e for e in board(client, owner, team_id, "daily")["entries"] if e["name"] == "Never Played")
    assert never["checkinStreak"] == 0

