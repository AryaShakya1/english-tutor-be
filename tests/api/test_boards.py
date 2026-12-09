"""The daily and weekly boards (TC-L03, TC-L04) and what teammates may see."""
from datetime import UTC, datetime

from sqlalchemy import text

from app.domain.clock import next_daily_at, npt_day_number
from app.domain.words import cluster_for_day
from tests.api.conftest import DAILY_WORD, TODAY, guess, start, wrong_words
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


def test_equal_guesses_are_split_by_who_finished_first(client, clock):  # TC-L01
    owner = sign_in_new_user(name="Owner")
    team_id, (ann, bob) = team_of(client, owner, "Ann", "Bob")
    clock.set(datetime(2026, 12, 2, 7, 0, tzinfo=UTC))
    play(client, bob, wrong=1)
    clock.set(datetime(2026, 12, 2, 8, 0, tzinfo=UTC))
    play(client, ann, wrong=1)
    assert [e["name"] for e in board(client, owner, team_id)["entries"][:2]] == ["Bob", "Ann"]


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


def test_old_games_without_a_finish_time_still_rank(client, engine):  # TC-L01
    owner = sign_in_new_user(name="Owner")
    team_id, (ann, bob) = team_of(client, owner, "Ann", "Bob")
    play(client, ann, wrong=1)
    play(client, bob, wrong=1)
    with engine.begin() as conn:
        conn.execute(text("UPDATE games SET finished_at = NULL WHERE player_id = :p"), {"p": str(ann.player_id)})
    assert [e["name"] for e in board(client, owner, team_id)["entries"][:2]] == ["Bob", "Ann"]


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
