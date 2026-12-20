"""The Dashboard check-in endpoint: which days count, the streaks, the week, and who may ask (TC-001 to TC-003, TC-008, TC-009, TC-014 to TC-018)."""
from sqlalchemy import event, update
from sqlalchemy.orm import Session

from app.db.models import Game, TeamMember
from app.db.session import get_engine
from app.domain.clock import date_of, next_daily_at
from tests.api.conftest import TODAY
from tests.api.test_boards import crossword_run, team_of
from tests.api.test_teams import join_new_user, make_team
from tests.conftest import sign_in_new_user


def checkin(client, who, team_id=None, expect=200):
    url = "/api/me/checkin" + (f"?teamId={team_id}" if team_id else "")
    res = client.get(url, headers=who.headers)
    assert res.status_code == expect, res.text
    return res.json()


def add_game(person, day, status="won", mode="daily"):
    """Writes one finished word straight to the database (the game's own tests cover how one is played)."""
    with Session(get_engine()) as s:
        s.add(Game(
            player_id=person.player_id, mode=mode, day=day if mode == "daily" else None, word="crane", status=status,
            started_day=day,
        ))
        s.commit()


def joined_on(team_id, person, day):
    """Sets the day a member joined: the database stamps real time, the tests run on a frozen clock."""
    with Session(get_engine()) as s:
        s.execute(
            update(TeamMember).where(TeamMember.team_id == team_id, TeamMember.user_id == person.user_id)
            .values(joined_at=next_daily_at(day - 1))
        )
        s.commit()


def everyone_joined_long_ago(team_id, *people):
    for person in people:
        joined_on(team_id, person, TODAY - 60)


def test_a_lost_daily_word_counts_a_practice_word_does_not(client):  # TC-001, TC-002
    person = sign_in_new_user(name="Asha")
    add_game(person, TODAY - 1, status="lost")
    add_game(person, TODAY, mode="practice", status="won")
    body = checkin(client, person)
    assert body["personalStreak"] == 1
    states = {w["date"]: w["state"] for w in body["week"]}
    assert states[str(date_of(TODAY))] == "today"  # the practice word did not check today in


def test_in_progress_and_abandoned_words_do_not_count(client):  # TC-001
    person = sign_in_new_user(name="Asha")
    add_game(person, TODAY, status="in_progress")
    add_game(person, TODAY - 1, status="abandoned")
    assert checkin(client, person)["personalStreak"] == 0


def test_solved_and_revealed_crosswords_count_in_progress_does_not(client):  # TC-003
    person = sign_in_new_user(name="Asha")
    crossword_run(person, day=TODAY - 2, status="revealed")
    crossword_run(person, day=TODAY - 1, status="solved")
    crossword_run(person, day=TODAY, status="in_progress")
    body = checkin(client, person)
    assert body["personalStreak"] == 2  # today still open: counted back from yesterday


def test_solo_shape_has_no_team_streak(client):  # TC-009
    person = sign_in_new_user(name="Asha")
    body = checkin(client, person)
    assert body["teamStreak"] is None and body["personalStreak"] == 0 and len(body["week"]) == 7


def test_a_member_gets_the_four_fields_and_a_week(client):  # TC-014
    owner = sign_in_new_user(name="Owner")
    team_id, (ann,) = team_of(client, owner, "Ann")
    everyone_joined_long_ago(team_id, owner, ann)
    add_game(owner, TODAY)
    add_game(ann, TODAY - 1)
    body = checkin(client, owner, team_id)
    assert set(body) == {"personalStreak", "teamStreak", "today", "week"}
    assert body["today"] == str(date_of(TODAY))
    assert body["personalStreak"] == 1 and body["teamStreak"] == 2  # Ann's yesterday + Owner's today
    assert [w["weekday"] for w in body["week"]] == ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    assert set(body["week"][0]) == {"date", "weekday", "state"}
    assert {w["state"] for w in body["week"]} <= {"done", "today", "missed", "upcoming"}
    assert sum(1 for w in body["week"] if w["date"] == str(date_of(TODAY))) == 1


def test_the_team_streak_counts_a_day_when_any_member_checked_in(client):  # TC-007
    owner = sign_in_new_user(name="Owner")
    team_id, (ann, bob) = team_of(client, owner, "Ann", "Bob")
    everyone_joined_long_ago(team_id, owner, ann, bob)
    add_game(ann, TODAY)
    crossword_run(bob, day=TODAY - 1, status="solved")
    add_game(owner, TODAY - 2, status="lost")
    body = checkin(client, owner, team_id)
    assert body["teamStreak"] == 3
    assert body["personalStreak"] == 0  # Owner played only two days ago and not yesterday or today


def test_days_before_someone_joined_do_not_count(client):  # TC-008
    owner = sign_in_new_user(name="Owner")
    team_id, (ann,) = team_of(client, owner, "Ann")
    everyone_joined_long_ago(team_id, owner)
    joined_on(team_id, ann, TODAY)
    add_game(ann, TODAY - 1)  # before Ann joined
    add_game(ann, TODAY - 2)
    body = checkin(client, owner, team_id)
    assert body["teamStreak"] == 0
    assert checkin(client, ann, team_id)["personalStreak"] == 2  # her own streak is hers whenever she played


def test_a_non_member_gets_404_and_signed_out_gets_401(client):  # TC-015, TC-016
    owner = sign_in_new_user(name="Owner")
    team_id = make_team(client, owner.headers)
    stranger = sign_in_new_user(name="Stranger")
    res = client.get(f"/api/me/checkin?teamId={team_id}", headers=stranger.headers)
    assert res.status_code == 404 and res.json()["error"] == "unknown-team"
    assert "Owner" not in res.text
    assert client.get("/api/me/checkin").status_code == 401


def test_a_bad_team_id_is_a_404(client):  # TC-017
    person = sign_in_new_user(name="Asha")
    for bad in ("not-a-uuid", "00000000-0000-0000-0000-000000000000"):
        res = client.get(f"/api/me/checkin?teamId={bad}", headers=person.headers)
        assert res.status_code == 404 and res.json()["error"] == "unknown-team"


def count_queries(client, who, team_id):
    seen = []
    engine = get_engine()

    def record(conn, cursor, statement, *rest):
        seen.append(statement)

    event.listen(engine, "before_cursor_execute", record)
    try:
        checkin(client, who, team_id)
    finally:
        event.remove(engine, "before_cursor_execute", record)
    return len(seen)


def test_the_number_of_queries_does_not_grow_with_the_team(client):  # TC-018
    small_owner = sign_in_new_user(name="Small")
    small_id, small_members = team_of(client, small_owner, "One")
    big_owner = sign_in_new_user(name="Big")
    big_id = make_team(client, big_owner.headers, "Big Group")  # team names are unique
    big_members = [join_new_user(client, big_id, big_owner.headers, name) for name in "ABCDE"]
    for person in big_members:
        add_game(person, TODAY)
        crossword_run(person, day=TODAY, status="solved")
    assert count_queries(client, big_owner, big_id) == count_queries(client, small_owner, small_id)
