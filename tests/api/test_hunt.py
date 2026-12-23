"""The daily Clue Hunt over HTTP."""
from datetime import UTC, datetime, timedelta

from app.domain import hunt as h
from tests.conftest import sign_in_new_user

URL = "/api/hunt/today"


def get(client, who):
    res = client.get(URL, headers=who.headers)
    assert res.status_code == 200, res.text
    return res.json()


def raw(client, who, path, **body):
    return client.post(f"{URL}/{path}", json={"day": h_day(client, who)} | body, headers=who.headers)


def h_day(client, who):
    return get(client, who)["day"]


def send(client, who, path, **body):
    res = raw(client, who, path, **body)
    assert res.status_code == 200, res.text
    return res.json()


def follow(client, who, clues=h.CLUES):
    """Walks the trail without a mistake, as far as `clues`."""
    m = h.mystery_of(h_day(client, who))
    for c in m["clues"][:clues]:
        view = send(client, who, "search", place=c["place"], had=0)
    return m, view


def test_a_new_player_sees_the_case_but_no_clue_and_no_answer(client, signed_in):
    view = get(client, signed_in)
    assert (view["stage"], view["clues"], view["riddle"], view["pointed"], view["ending"], view["score"]) == ("new", [], None, None, None, 500)
    assert get(client, signed_in) == view
    begun = send(client, signed_in, "begin")
    m = h.mystery_of(view["day"])
    assert (begun["stage"], begun["clues"], begun["total"], begun["riddle"], begun["pointed"]) == ("explore", [], 4, None, m["clues"][0]["place"])  # the first lies in the open
    assert m["story"] not in str(begun)
    assert send(client, signed_in, "begin") == begun  # beginning again does not start the clock again


def test_a_whole_hunt(client, clock, signed_in):
    send(client, signed_in, "begin")
    m, _ = follow(client, signed_in, 1)
    send(client, signed_in, "search", place=m["clues"][-1]["place"], had=0)
    clock.set(clock.now() + timedelta(minutes=6, seconds=12))
    m, done = follow(client, signed_in)
    assert (done["stage"], done["score"], done["streak"], done["bestScore"], done["totalScore"], done["riddle"]) == ("solved", 490, 1, 490, 490, None)
    assert done["ending"] == {"who": {"id": m["who"], "name": h.FIGURES[m["who"]]}, "story": m["story"], "seconds": 372} and done["bestSeconds"] == 372
    assert send(client, signed_in, "search", place=0, had=1) == done == send(client, signed_in, "hint", had=0)  # over is over


def test_one_solved_before_the_hunt_moved_still_opens(client, signed_in):
    from sqlalchemy.orm import Session

    from app.db.models import HuntRun
    from app.db.session import get_engine

    solved(signed_in, 420, 0)
    with Session(get_engine()) as s:
        s.query(HuntRun).one().mystery = {"figures": ["knight"], "clues": []}
        s.commit()
    view = get(client, signed_in)
    assert (view["stage"], view["score"]) == ("solved", 420) and view["ending"]["story"]


def test_each_clue_leads_to_the_next_and_nothing_further_is_told(client, signed_in):
    view = send(client, signed_in, "begin")
    clues = h.mystery_of(view["day"])["clues"]
    for i, c in enumerate(clues):
        view = send(client, signed_in, "search", place=c["place"], had=0)
        assert [x["text"] for x in view["clues"]] == [x["text"] for x in clues[: i + 1]]
        ahead = clues[i + 1 :]
        assert view["riddle"] == (ahead[0]["riddle"] if ahead else None) and view["stage"] == ("explore" if ahead else "solved")
        assert (not ahead or view["ending"] is None) and all(x["text"] not in str(view) for x in ahead) and all(x["riddle"] not in str(view) for x in ahead[1:])
        assert view["pointed"] is None and view["score"] == 500


def test_the_wrong_place_costs_once_and_an_empty_place_nothing(client, signed_in):
    send(client, signed_in, "begin")
    m, _ = follow(client, signed_in, 1)
    first, second, last = m["clues"][0], m["clues"][1], m["clues"][-1]
    for _ in range(2):  # the same search sent twice
        view = send(client, signed_in, "search", place=last["place"], had=0)
        assert (view["wrongSearches"], view["score"], len(view["clues"])) == (1, 490, 1)  # a later clue cannot be found early
    assert send(client, signed_in, "search", place=first["place"], had=1) == view
    view = send(client, signed_in, "search", place=second["place"], had=1)
    assert (view["wrongSearches"], len(view["clues"])) == (1, 2)
    assert send(client, signed_in, "search", place=second["place"], had=1) == view


def test_a_hint_shows_the_place_and_a_double_tap_buys_one(client, signed_in):
    send(client, signed_in, "begin")
    assert send(client, signed_in, "hint", had=0)["hints"] == 0  # the first clue is in the light already
    m, dark = follow(client, signed_in, 1)
    assert dark["pointed"] is None
    one = send(client, signed_in, "hint", had=0)
    assert (one["pointed"], one["hints"], one["score"]) == (m["clues"][1]["place"], 1, 475)
    assert send(client, signed_in, "hint", had=0) == one == send(client, signed_in, "hint", had=1)  # still waiting to be picked up
    _, view = follow(client, signed_in, 2)
    assert view["pointed"] is None
    assert send(client, signed_in, "hint", had=1)["score"] == 450


def test_bad_requests_change_nothing(client, signed_in):
    assert client.get(URL).status_code == 401
    assert raw(client, signed_in, "search", place=0, had=0).status_code == 400  # not begun
    view = send(client, signed_in, "begin")
    for path, body in [
        ("search", {"place": len(h.PLACES)}), ("search", {"place": -1}), ("search", {"place": "0"}), ("search", {"place": True}), ("search", {}),
        ("search", {"day": None, "place": 0}),
    ]:
        assert raw(client, signed_in, path, **body).status_code == 400, (path, body)
    assert client.post(f"{URL}/search", json={"day": view["day"], "place": 0}, headers=signed_in.headers | {"Origin": "https://evil.example"}).status_code == 403
    assert get(client, signed_in) == view


def test_yesterdays_page_is_told_a_new_mystery_has_arrived(client, clock, signed_in):
    old = send(client, signed_in, "begin")
    clock.set(clock.now() + timedelta(days=1))
    res = client.post(f"{URL}/search", json={"day": old["day"], "place": 0}, headers=signed_in.headers)
    assert (res.status_code, res.json()["error"]) == (409, "puzzle-changed")
    assert get(client, signed_in)["stage"] == "new"


def solved(who, score, *days_ago, done=True):
    from sqlalchemy.orm import Session

    from app.db.models import HuntRun
    from app.db.session import get_engine
    from tests.api.conftest import TODAY

    with Session(get_engine()) as s:
        for back in days_ago:
            stamp = datetime(2026, 12, 2, 6, 0, tzinfo=UTC) - timedelta(days=back)
            s.add(HuntRun(player_id=who.player_id, day=TODAY - back, mystery=h.mystery_of(TODAY - back), found=list(range(h.CLUES)) if done else [], hints=[], score=score, started_at=stamp, finished_at=stamp if done else None))
        s.commit()


def test_a_solved_hunt_counts_on_every_board_and_an_unfinished_one_on_none(client):
    from tests.api.conftest import TODAY
    from tests.api.test_boards import board, play as play_word, team_of
    from tests.api.test_checkin import joined_on
    from tests.api.test_rankings import players_board, teams_board

    owner = sign_in_new_user(name="Owner")
    team_id, (ann, bob) = team_of(client, owner, "Ann", "Bob")
    joined_on(team_id, ann, TODAY - 1)
    play_word(client, owner)  # 10 for the word
    solved(owner, 100, 0)  # and 2
    solved(ann, 475, 0, 1, 2)  # 9 each; the third day is from before joining the team
    solved(bob, 400, 0, done=False)
    daily = board(client, owner, team_id)
    assert [(e["name"], e["rank"], e["points"], e["huntPoints"]) for e in daily["entries"]] == [("Owner", 1, 12, 2), ("Ann", 2, 9, 9), ("Bob", None, 0, 0)]
    ever = {e["name"]: e for e in board(client, owner, team_id, "alltime")["entries"]}
    assert (ever["Ann"]["points"], ever["Ann"]["huntPoints"], ever["Ann"]["daysActive"]) == (18, 18, 2)
    assert [(p["name"], p["huntPoints"], p["points"]) for p in players_board(client, owner)["players"]] == [("Ann", 27, 27), ("Owner", 2, 12)]
    team = teams_board(client, owner)["teams"][0]
    assert (team["huntPoints"], team["points"]) == (20, 30)
    assert get(client, ann)["streak"] == 3
