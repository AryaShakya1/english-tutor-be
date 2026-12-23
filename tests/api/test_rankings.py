"""The cross-team and global boards: who is listed, what leaves the server, and what they cost (TC-021 to TC-028)."""
from datetime import timedelta

import pytest
from sqlalchemy import event
from sqlalchemy.orm import Session

from app.db.models import Game
from app.db.session import get_engine
from app.domain.scoring import word_points
from tests.api.conftest import TODAY
from tests.api.test_checkin import joined_on
from tests.api.test_teams import make_team
from tests.conftest import sign_in_new_user

GAME_POINTS = word_points(True, 3, 0)  # what one won word in three guesses is worth


def bulk_games(person, n, *, finished=None):
    """`n` won daily words in three guesses, on the n days before today, written straight to the database."""
    with Session(get_engine()) as s:
        for back in range(1, n + 1):
            s.add(Game(
                player_id=person.player_id, mode="daily", day=TODAY - back, word="crane", status="won", won=True,
                guesses=["slate", "pride", "crane"], started_day=TODAY - back, finished_at=finished,
            ))
        s.commit()


def teams_board(client, who, range_name="alltime", expect=200):
    res = client.get(f"/api/leaderboard/teams?range={range_name}", headers=who.headers)
    assert res.status_code == expect, res.text
    return res.json()


def players_board(client, who, range_name="alltime", expect=200):
    res = client.get(f"/api/leaderboard/players?range={range_name}", headers=who.headers)
    assert res.status_code == expect, res.text
    return res.json()


def world(client, sizes, viewer_games=None):
    """One team per entry of `sizes` (its creator has that many won words, joined long ago); returns the creators."""
    creators = []
    for i, n in enumerate(sizes):
        creator = sign_in_new_user(name=f"Creator {i:02d}")
        team = make_team(client, creator.headers, f"Team {i:02d}")
        joined_on(team, creator, TODAY - 400)
        bulk_games(creator, n)
        creators.append(creator)
    return creators


def test_the_top_twenty_teams_and_the_viewers_team_with_its_real_rank(client):  # TC-021
    creators = world(client, list(range(1, 26)))  # team i has i won words, so Team 24 leads and Team 02 is 24th
    viewer = creators[2]  # three words: 23rd of 25
    body = teams_board(client, viewer)
    ranks = [t["rank"] for t in body["teams"]]
    assert ranks == list(range(1, 21)) + [23]
    assert [t["name"] for t in body["teams"][:2]] == ["Team 24", "Team 23"]
    mine = body["teams"][-1]
    assert mine["isYours"] is True and mine["name"] == "Team 02" and mine["points"] == 3 * GAME_POINTS and sum(t["isYours"] for t in body["teams"]) == 1
    assert body["range"] == "alltime" and body["teams"][0]["points"] == 25 * GAME_POINTS and body["teams"][0]["members"] == 1


def test_a_team_item_holds_a_name_a_size_and_totals_only(client):  # TC-022
    creators = world(client, [2, 1])
    other = sign_in_new_user(name="Zed Hidden", email="zed.hidden@example.com")
    from tests.api.test_teams import invite, join
    team = client.get("/api/teams", headers=creators[0].headers).json()["teams"][0]["id"]
    assert join(client, other.headers, invite(client, creators[0].headers, team).json()["code"]).status_code == 200
    res = client.get("/api/leaderboard/teams?range=alltime", headers=creators[1].headers)
    assert set(res.json()["teams"][0]) == {"rank", "teamId", "name", "members", "crosswordPoints", "wordPoints", "worldPoints", "huntPoints", "points", "isYours"}
    assert "Zed" not in res.text and "example.com" not in res.text and "Creator 00" not in res.text


def test_ties_go_to_the_bigger_team_and_games_before_joining_do_not_count(client):  # TC-023
    small, big = world(client, [3, 3])
    from tests.api.test_teams import invite, join
    big_team = client.get("/api/teams", headers=big.headers).json()["teams"][0]["id"]
    helper = sign_in_new_user(name="Helper")
    assert join(client, helper.headers, invite(client, big.headers, big_team).json()["code"]).status_code == 200
    bulk_games(helper, 5)  # five words from before Helper joined this team's day: none counts for the team
    body = teams_board(client, small)
    assert [(t["name"], t["points"], t["members"]) for t in body["teams"]] == [
        ("Team 01", 3 * GAME_POINTS, 2), ("Team 00", 3 * GAME_POINTS, 1)
    ]


def test_the_top_twenty_players_and_the_viewer_with_their_real_rank(client):  # TC-024
    people = [sign_in_new_user(name=f"Player {i:02d}") for i in range(30)]
    for i, person in enumerate(people):
        bulk_games(person, i + 1)
    viewer = people[3]  # four words: 27th of 30
    body = players_board(client, viewer)
    assert [p["rank"] for p in body["players"]] == list(range(1, 21)) + [27]
    assert body["players"][-1]["isYou"] is True and sum(p["isYou"] for p in body["players"]) == 1
    assert body["players"][0]["points"] == 30 * GAME_POINTS and body["players"][0]["streak"] >= 1


def test_someone_who_finished_nothing_is_not_listed_and_no_email_leaks(client):  # TC-025
    quiet = sign_in_new_user(email="quiet.one@example.com")
    nameless = sign_in_new_user(email="kiran.rai@example.com")
    bulk_games(nameless, 1)
    res = client.get("/api/leaderboard/players?range=alltime", headers=quiet.headers)
    body = res.json()
    assert [p["name"] for p in body["players"]] == [f"Player {str(nameless.user_id)[:4]}"]
    assert set(body["players"][0]) == {"rank", "userId", "name", "picture", "isYou", "streak", "crosswordPoints", "wordPoints", "worldPoints", "huntPoints", "points"}
    assert "kiran" not in res.text and "quiet.one" not in res.text and "example.com" not in res.text


def test_ties_go_to_the_earlier_finish_solo_players_appear_and_each_range_has_its_window(client, clock):  # TC-026
    late, early = sign_in_new_user(name="Aaa Late"), sign_in_new_user(name="Zzz Early")
    now = clock.now()
    bulk_games(late, 2, finished=now - timedelta(hours=1))
    bulk_games(early, 2, finished=now - timedelta(hours=5))
    body = players_board(client, late)
    assert [(p["name"], p["rank"]) for p in body["players"]] == [("Zzz Early", 1), ("Aaa Late", 2)]  # earlier first, though later in the alphabet
    old = sign_in_new_user(name="Old Timer")
    with Session(get_engine()) as s:
        s.add(Game(player_id=old.player_id, mode="daily", day=TODAY - 40, word="crane", status="won", won=True, guesses=["crane"], started_day=TODAY - 40))
        s.commit()
    clock.set(clock.now() + timedelta(minutes=2))  # past the kept lists, so the new game is read
    names = lambda r: [p["name"] for p in players_board(client, late, r)["players"]]  # noqa: E731
    assert "Old Timer" in names("alltime") and "Old Timer" not in names("month") and "Old Timer" not in names("week")
    assert players_board(client, late, "month")["from"] == "2026-12-01"


def test_the_day_range_counts_only_todays_games(client):  # TC-001, TC-002
    from app.db.models import Game as G
    today_p, yday_p = sign_in_new_user(name="Today P"), sign_in_new_user(name="Yday P")
    with Session(get_engine()) as s:
        for person, day in ((today_p, TODAY), (yday_p, TODAY - 1)):
            s.add(G(player_id=person.player_id, mode="daily", day=day, word="crane", status="won", won=True,
                    guesses=["slate", "pride", "crane"], started_day=day))
        s.commit()
    team = make_team(client, today_p.headers, "Day Team")  # before the first read: the lists are kept for a minute
    joined_on(team, today_p, TODAY - 400)
    idle = sign_in_new_user(name="Idle Creator")
    joined_on(make_team(client, idle.headers, "Idle Team"), idle, TODAY - 400)
    body = players_board(client, today_p, "day")
    assert body["range"] == "day" and body["from"] == body["to"]
    assert [(p["name"], p["points"]) for p in body["players"]] == [("Today P", GAME_POINTS)]
    clock_free = teams_board(client, today_p, "day")["teams"]
    assert [(t["name"], t["points"]) for t in clock_free] == [("Day Team", GAME_POINTS), ("Idle Team", 0)]


def test_alltime_is_still_accepted(client):  # TC-003
    who = sign_in_new_user(name="Asha")
    assert players_board(client, who, "alltime")["range"] == "alltime"


def test_an_unknown_range_is_refused_and_signed_out_is_401(client):  # TC-026
    who = sign_in_new_user(name="Asha")
    for url in ("teams", "players"):
        res = client.get(f"/api/leaderboard/{url}?range=year", headers=who.headers)
        assert res.status_code == 400 and res.json()["error"] == "bad-request"
        assert client.get(f"/api/leaderboard/{url}?range=week").status_code == 401


def statements(client, who, path):
    seen = []
    engine = get_engine()

    def record(conn, cursor, statement, *rest):
        seen.append(statement)

    event.listen(engine, "before_cursor_execute", record)
    try:
        assert client.get(path, headers=who.headers).status_code == 200
    finally:
        event.remove(engine, "before_cursor_execute", record)
    return seen


def test_the_number_of_queries_does_not_grow_with_teams_or_players(client, clock):  # TC-027
    creators = world(client, [1, 2, 3])
    clock.set(clock.now() + timedelta(minutes=5))  # past the kept lists
    few_teams = len(statements(client, creators[0], "/api/leaderboard/teams?range=alltime"))
    few_players = len(statements(client, creators[0], "/api/leaderboard/players?range=alltime"))
    world_more = [sign_in_new_user(name=f"Extra {i}") for i in range(20)]
    for i, person in enumerate(world_more):
        bulk_games(person, 1)
        joined_on(make_team(client, person.headers, f"Extra Team {i}"), person, TODAY - 400)
    clock.set(clock.now() + timedelta(minutes=5))
    assert len(statements(client, creators[0], "/api/leaderboard/teams?range=alltime")) == few_teams
    assert len(statements(client, creators[0], "/api/leaderboard/players?range=alltime")) == few_players


def reads_games(seen):
    return [s for s in seen if "FROM games" in s or "FROM crossword_runs" in s]


@pytest.mark.parametrize("path", ["teams", "players"])
def test_the_ranked_lists_are_kept_for_a_minute(client, clock, path):  # TC-028
    creators = world(client, [1, 2])
    url = f"/api/leaderboard/{path}?range=alltime"
    assert reads_games(statements(client, creators[0], url))  # built
    clock.set(clock.now() + timedelta(seconds=30))
    assert not reads_games(statements(client, creators[0], url))  # kept
    clock.set(clock.now() + timedelta(seconds=31))
    assert reads_games(statements(client, creators[0], url))  # a minute later: built again


def test_the_viewers_flag_is_applied_per_viewer_on_the_kept_list(client):  # TC-028
    creators = world(client, [1, 2])
    first = teams_board(client, creators[0])
    second = teams_board(client, creators[1])
    assert [t["name"] for t in first["teams"] if t["isYours"]] == ["Team 00"]
    assert [t["name"] for t in second["teams"] if t["isYours"]] == ["Team 01"]


def test_someone_with_only_zero_point_games_is_not_listed(client):  # FR-12
    loser = sign_in_new_user(name="Zero Zed")
    viewer = sign_in_new_user(name="Viewer")
    with Session(get_engine()) as s:
        s.add(Game(
            player_id=loser.player_id, mode="daily", day=TODAY - 1, word="crane", status="lost", won=False,
            guesses=["slate"] * 6, started_day=TODAY - 1, finished_at=None,
        ))
        s.commit()
    assert [p["name"] for p in players_board(client, viewer)["players"]] == []
