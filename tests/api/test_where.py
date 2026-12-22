"""The daily "Where am I?" over HTTP."""
from datetime import UTC, datetime, timedelta

from app.domain import where as w
from app.domain.clock import npt_day_number
from tests.conftest import sign_in_new_user

URL = "/api/where/today"


def get(client, who):
    res = client.get(URL, headers=who.headers)
    assert res.status_code == 200, res.text
    return res.json()


def send(client, who, view, guess):
    return client.post(f"{URL}/guess", json={"day": view["day"], "at": view["at"], "shown": view["shown"], "guess": guess}, headers=who.headers)


def right(view):
    return w.countries_of(view["day"])[view["at"]]


def play(client, who, answers=5):
    view = get(client, who)
    for _ in range(answers):
        view = send(client, who, view, right(view)).json()
    return view


def test_a_new_player_sees_one_clue_and_nothing_that_gives_the_country_away(client, signed_in):
    view = get(client, signed_in)
    assert (view["at"], view["shown"], view["score"], view["streak"], view["finished"]) == (0, 1, 0, 0, False)
    code = right(view)
    assert view["clues"] == w.clues_of(code)[:1] and view["answers"] == [] and f'"{code}"' not in str(view).replace("'", '"')
    assert get(client, signed_in) == view


def test_points_fall_with_each_clue_and_each_wrong_guess(client, signed_in):
    view = send(client, signed_in, get(client, signed_in), None).json()  # the next clue
    assert (view["shown"], len(view["clues"])) == (2, 2)
    wrong = "FR" if right(view) != "FR" else "JP"
    view = send(client, signed_in, view, wrong).json()
    assert view["shown"] == 3 and view["misses"][0]["code"] == wrong and view["misses"][0]["km"] >= 100
    assert send(client, signed_in, view, wrong).json() == view  # the same wrong guess again costs nothing
    code = right(view)
    view = send(client, signed_in, view, code).json()
    assert view["answers"] == [{"code": code, "points": 50}]
    assert (view["at"], view["shown"], view["misses"], view["score"]) == (1, 1, [], 50)


def test_giving_up_after_the_last_clue_is_worth_nothing(client, signed_in):
    view = get(client, signed_in)
    for _ in range(4):
        view = send(client, signed_in, view, None).json()
    assert view["answers"][0]["points"] == 0 and view["at"] == 1


def test_a_request_sent_twice_changes_nothing(client, signed_in):
    first = get(client, signed_in)
    once = send(client, signed_in, first, None).json()
    assert send(client, signed_in, first, None).json() == once
    done = send(client, signed_in, once, right(once)).json()
    assert send(client, signed_in, once, right(once)).json() == done


def test_a_full_game_keeps_the_score_and_is_over_until_midnight(client, clock, signed_in):
    view = play(client, signed_in)
    assert view["finished"] and view["clues"] == [] and view["shown"] == 0
    assert (view["score"], view["bestScore"], view["totalScore"], view["streak"]) == (500, 500, 500, 1)
    assert send(client, signed_in, view, "NP").json() == view
    clock.set(clock.at + timedelta(days=1))
    tomorrow = get(client, signed_in)
    assert not tomorrow["finished"] and (tomorrow["streak"], tomorrow["totalScore"], tomorrow["score"]) == (1, 500, 0)
    assert send(client, signed_in, view, None).json()["error"] == "puzzle-changed"


def test_the_streak_grows_each_day_and_ends_with_a_missed_or_unfinished_one(client, clock, signed_in):
    start = clock.at
    for i in range(3):
        clock.set(start + timedelta(days=i))
        assert play(client, signed_in)["streak"] == i + 1
    clock.set(start + timedelta(days=3))
    play(client, signed_in, answers=2)
    clock.set(start + timedelta(days=4))
    view = get(client, signed_in)
    assert (view["streak"], view["bestStreak"], view["totalScore"], view["bestScore"]) == (0, 3, 1700, 500)


def test_everyone_gets_the_same_countries_and_their_own_score(client, clock, signed_in):
    other = sign_in_new_user()
    play(client, signed_in)
    view = get(client, other)
    assert view["clues"] == w.clues_of(w.countries_of(npt_day_number(clock.at))[0])[:1] and view["totalScore"] == 0


def test_what_is_refused(client, signed_in):
    view = get(client, signed_in)
    assert client.get(URL).status_code == 401
    for bad in ({"guess": "XX"}, {"guess": 5}, {"at": None}, {"shown": "1"}, {"day": True}):
        body = {"day": view["day"], "at": 0, "shown": 1, "guess": None} | bad
        assert client.post(f"{URL}/guess", json=body, headers=signed_in.headers).status_code == 400, bad
    assert client.post(f"{URL}/guess", json={"day": view["day"], "at": 0, "shown": 1}, headers=signed_in.headers | {"Origin": "https://evil.example"}).status_code == 403
    assert get(client, signed_in) == view


def finished(who, score, *days_ago, done=True):
    """Days of the game written straight to the database."""
    from sqlalchemy.orm import Session

    from app.db.models import WhereRun
    from app.db.session import get_engine
    from tests.api.conftest import TODAY

    with Session(get_engine()) as s:
        for back in days_ago:
            stamp = datetime(2026, 12, 2, 6, 0, tzinfo=UTC) - timedelta(days=back)
            s.add(WhereRun(player_id=who.player_id, day=TODAY - back, codes=[], points=[], misses=[], score=score, finished_at=stamp if done else None))
        s.commit()


def test_a_finished_day_counts_on_every_board_and_an_unfinished_one_on_none(client):
    from tests.api.conftest import TODAY
    from tests.api.test_boards import board, play as play_word, team_of
    from tests.api.test_checkin import joined_on
    from tests.api.test_rankings import players_board, teams_board

    owner = sign_in_new_user(name="Owner")
    team_id, (ann, bob) = team_of(client, owner, "Ann", "Bob")
    joined_on(team_id, ann, TODAY - 1)
    play_word(client, owner)  # 10 for the word
    finished(owner, 100, 0)  # and 2
    finished(ann, 475, 0, 1, 2)  # 9 each; the third day is from before joining the team
    finished(bob, 400, 0, done=False)
    daily = board(client, owner, team_id)
    assert [(e["name"], e["rank"], e["points"], e["wordPoints"], e["crosswordPoints"], e["worldPoints"]) for e in daily["entries"]] == [
        ("Owner", 1, 12, 10, 0, 2), ("Ann", 2, 9, 0, 0, 9), ("Bob", None, 0, 0, 0, 0),
    ]
    assert daily["summary"]["points"] == 21
    month = {e["name"]: e for e in board(client, owner, team_id, "alltime")["entries"]}
    assert (month["Ann"]["points"], month["Ann"]["worldPoints"], month["Ann"]["daysActive"], month["Ann"]["averagePoints"]) == (18, 18, 2, 9.0)
    people = players_board(client, owner)["players"]
    assert [(p["name"], p["worldPoints"], p["points"]) for p in people] == [("Ann", 27, 27), ("Owner", 2, 12)]
    team = teams_board(client, owner)["teams"][0]
    assert (team["wordPoints"], team["worldPoints"], team["points"]) == (10, 20, 30)
