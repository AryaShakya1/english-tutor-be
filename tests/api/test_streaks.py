"""The team's streak boards (TC-010, TC-011, TC-013) and what they may show (TC-026)."""
from sqlalchemy import update
from sqlalchemy.orm import Session

from app.db.models import Player
from app.db.session import get_engine
from tests.api.test_boards import crossword_run, play, team_of
from tests.api.test_teams import make_team
from tests.api.conftest import DAILY_WORD, TODAY
from tests.conftest import sign_in_new_user


def streaks(client, who, team_id):
    res = client.get(f"/api/teams/{team_id}/streaks", headers=who.headers)
    assert res.status_code == 200, res.text
    return res.json()


def set_word_streak(person, streak, best, last_day=TODAY):
    with Session(get_engine()) as s:
        s.execute(update(Player).where(Player.id == person.player_id).values(streak=streak, best=best, last_played_day=last_day))
        s.commit()


def test_the_streak_boards_rank_each_game_on_its_own(client):  # TC-010
    owner = sign_in_new_user(name="Owner")
    team_id, (ann, bob) = team_of(client, owner, "Ann", "Bob")
    set_word_streak(owner, 4, 6)
    set_word_streak(ann, 4, 5)
    set_word_streak(bob, 0, 2, last_day=TODAY - 5)  # lapsed: reads 0, best kept
    for d in (TODAY - 2, TODAY - 1, TODAY):
        crossword_run(bob, day=d, status="solved")
    body = streaks(client, owner, team_id)
    assert set(body) == {"teamId", "word", "crossword"}
    assert [(e["name"], e["rank"], e["streak"], e["best"]) for e in body["word"]] == [
        ("Owner", 1, 4, 6), ("Ann", 1, 4, 5), ("Bob", None, 0, 2),  # equal streaks share the rank; the longer best lists first
    ]
    assert [(e["name"], e["rank"], e["streak"], e["best"]) for e in body["crossword"]] == [
        ("Bob", 1, 3, 3), ("Ann", None, 0, 0), ("Owner", None, 0, 0),
    ]
    assert [e["isYou"] for e in body["word"]] == [True, False, False]
    assert set(body["word"][0]) == {"userId", "name", "picture", "isYou", "rank", "streak", "best"}


def test_a_lapsed_or_broken_streak_reads_zero_and_a_revealed_day_breaks_it(client):  # TC-013
    owner = sign_in_new_user(name="Owner")
    team_id, (ann, bob) = team_of(client, owner, "Ann", "Bob")
    for d in (TODAY - 2, TODAY - 1, TODAY):
        crossword_run(ann, day=d, status="solved")
    crossword_run(bob, day=TODAY - 2, status="solved")
    crossword_run(bob, day=TODAY - 1, status="revealed")
    crossword_run(bob, day=TODAY, status="solved")
    rows = {e["name"]: (e["streak"], e["best"]) for e in streaks(client, owner, team_id)["crossword"]}
    assert rows["Ann"] == (3, 3) and rows["Bob"] == (1, 1)


def test_only_members_can_read_the_streaks(client):  # TC-011
    owner = sign_in_new_user(name="Owner")
    team_id = make_team(client, owner.headers)
    stranger = sign_in_new_user(name="Stranger")
    res = client.get(f"/api/teams/{team_id}/streaks", headers=stranger.headers)
    assert res.status_code == 404 and res.json()["error"] == "unknown-team"
    assert client.get(f"/api/teams/{team_id}/streaks").status_code == 401


def test_the_streak_boards_show_no_word_guess_or_letters(client):  # TC-026
    owner = sign_in_new_user(name="Owner")
    team_id, (ann,) = team_of(client, owner, "Ann")
    play(client, ann)
    crossword_run(ann, status="solved")
    text = client.get(f"/api/teams/{team_id}/streaks", headers=owner.headers).text.lower()
    assert DAILY_WORD not in text and "letters" not in text and "solution" not in text


def test_me_carries_the_live_crossword_streak(client):  # TC-014
    person = sign_in_new_user(name="Asha")
    for d in (TODAY - 1, TODAY):
        crossword_run(person, day=d, status="solved")
    body = client.get("/api/me", headers=person.headers).json()
    assert body["crosswordStreak"] == 2 and body["stats"]["streak"] == 0
