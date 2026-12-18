"""Teams over HTTP: create, caps, names, invites, join, leave, remove, delete, default (TC-T01 to T13)."""
import hashlib
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from sqlalchemy import text

from app.services import team_service
from tests.api.conftest import me
from tests.conftest import sign_in_new_user


def create(client, headers, name="Study Group"):
    return client.post("/api/teams", json={"name": name}, headers=headers)


def invite(client, headers, team_id):
    return client.post(f"/api/teams/{team_id}/invites", headers=headers)


def join(client, headers, code):
    return client.post("/api/teams/join", json={"code": code}, headers=headers)


def make_team(client, headers, name="Study Group"):
    return create(client, headers, name).json()["id"]


def join_new_user(client, team_id, creator_headers, name=None):
    """A new signed-in user who joins the team through a real code."""
    person = sign_in_new_user(name=name)
    res = join(client, person.headers, invite(client, creator_headers, team_id).json()["code"])
    assert res.status_code == 200, res.text
    return person


def error(res):
    return res.json()["error"]


def count(engine, sql):
    with engine.connect() as conn:
        return conn.execute(text(sql)).scalar()


# ---------------------------------------------------------------- creating


def test_create_team_makes_the_creator_a_member_and_the_default(client, headers):  # TC-T01
    res = create(client, headers)
    assert res.status_code == 200
    body = res.json()
    assert body["name"] == "Study Group" and body["isCreator"] is True and body["isDefault"] is True and body["memberCount"] == 1
    assert body["maxMembers"] == 12
    assert client.get("/api/teams", headers=headers).json()["teams"] == [body]
    mine = me(client, headers).json()
    assert mine["teams"] == [body] and mine["defaultTeamId"] == body["id"] and mine["soloChosen"] is False
    assert mine["user"]["role"] == "user"


@pytest.mark.parametrize(("name", "ok"), [("ab", False), ("abc", True), ("x" * 40, True), ("x" * 41, False), ("   ", False)])
def test_team_name_length(client, headers, name, ok):  # TC-T02
    assert (create(client, headers, name).status_code == 200) is ok


@pytest.mark.parametrize("name", ["<script>alert(1)</script>", "Team <b>", "emoji \U0001F600 team"])
def test_team_names_reject_markup_and_odd_characters(client, headers, name):  # TC-T02
    res = create(client, headers, name)
    assert res.status_code == 400 and error(res) == "bad-request"


def test_look_alike_and_composed_names_are_the_same_name(client, headers):
    assert create(client, headers, "Caf\u00e9 Club").status_code == 200
    assert error(create(client, sign_in_new_user().headers, "Cafe\u0301 Club")) == "name-taken"  # decomposed e + accent
    assert error(create(client, sign_in_new_user().headers, "\uff23af\u00e9 Club")) == "name-taken"  # fullwidth C


def test_team_name_spaces_are_collapsed_and_punctuation_allowed(client, headers):
    assert create(client, headers, "  Nepal   Visa -  Prep (2026)!  ").json()["name"] == "Nepal Visa - Prep (2026)!"


def test_names_are_unique_across_the_app_ignoring_case_and_spaces_and_free_again_after_delete(client, headers):  # TC-T02
    team_id = make_team(client, headers, "Study Group")
    other = sign_in_new_user().headers
    for clash in ("study group", "  STUDY   GROUP "):
        res = create(client, other, clash)
        assert res.status_code == 409 and error(res) == "name-taken"
    assert client.delete(f"/api/teams/{team_id}", headers=headers).status_code == 200
    assert create(client, other, "study group").status_code == 200


def test_the_fourth_team_is_refused_whether_created_or_joined(client, headers):  # TC-T03
    for n in range(3):
        make_team(client, headers, f"Team number {n}")
    res = create(client, headers, "One too many")
    assert res.status_code == 409 and error(res) == "team-limit"
    creator = sign_in_new_user().headers
    elsewhere = make_team(client, creator, "Elsewhere")
    res = join(client, headers, invite(client, creator, elsewhere).json()["code"])
    assert error(res) == "team-limit"
    assert count_members(client, creator, elsewhere) == 1


def count_members(client, headers, team_id):
    return next(t["memberCount"] for t in client.get("/api/teams", headers=headers).json()["teams"] if t["id"] == team_id)


def test_two_joins_at_once_by_a_user_with_two_teams_end_with_exactly_three(client, make_client, headers, engine):  # TC-T04
    for n in range(2):
        make_team(client, headers, f"Mine {n}")
    codes = []
    for n in range(2):
        owner = sign_in_new_user().headers
        team_id = make_team(client, owner, f"Other {n}")
        codes.append(invite(client, owner, team_id).json()["code"])
    clients = [make_client(), make_client()]
    barrier = threading.Barrier(2)

    def go(i):
        barrier.wait()
        return join(clients[i], headers, codes[i]).status_code

    with ThreadPoolExecutor(2) as pool:
        statuses = sorted(pool.map(go, range(2)))
    assert statuses == [200, 409]
    assert count(engine, "SELECT max(c) FROM (SELECT count(*) c FROM team_members GROUP BY user_id) t") == 3


# ---------------------------------------------------------------- invites and joining


def test_invite_shape_and_only_a_hash_is_stored(client, headers, engine):  # TC-T06
    team_id = make_team(client, headers)
    res = invite(client, headers, team_id)
    body = res.json()
    assert res.status_code == 200 and set(body) == {"inviteId", "code", "expiresAt", "expiresInSeconds"}
    assert body["expiresInSeconds"] == 600
    plain = body["code"].replace("-", "")
    assert len(body["code"]) == 7 and body["code"][3] == "-" and len(plain) == 6
    assert all(c in team_service.CODE_ALPHABET for c in plain)
    with engine.connect() as conn:
        stored = conn.execute(text("SELECT token_hash FROM team_invites")).scalar()
    assert stored == team_service.hash_code(plain) and plain not in stored
    assert stored != hashlib.sha256(plain.encode()).hexdigest()  # keyed with the server secret, not a bare hash
    assert plain not in client.get("/api/teams", headers=headers).text


def test_join_with_the_code_adds_the_user_and_the_code_is_single_use(client, headers):  # TC-T07
    team_id = make_team(client, headers)
    code = invite(client, headers, team_id).json()["code"]
    friend, stranger = sign_in_new_user().headers, sign_in_new_user().headers
    res = join(client, friend, code)
    assert res.status_code == 200 and res.json()["id"] == team_id and res.json()["isCreator"] is False and res.json()["isDefault"] is True
    assert res.json()["memberCount"] == 2
    again = join(client, stranger, code)
    assert again.status_code == 409 and error(again) == "invite-used"
    assert count_members(client, headers, team_id) == 2


@pytest.mark.parametrize("form", ["{}", "{lower}", "{plain}", " {} "])
def test_the_code_may_be_typed_with_or_without_dash_in_any_case(client, headers, form):
    team_id = make_team(client, headers)
    code = invite(client, headers, team_id).json()["code"]
    typed = form.format(code, lower=code.lower(), plain=code.replace("-", ""))
    assert join(client, sign_in_new_user().headers, typed).status_code == 200


def test_the_code_works_at_9_59_and_expires_at_10_00(client, clock, headers):  # TC-T07
    team_id = make_team(client, headers)
    early = invite(client, headers, team_id).json()
    late = invite(client, headers, team_id).json()
    clock.set(clock.now() + timedelta(minutes=9, seconds=59))
    assert join(client, sign_in_new_user().headers, early["code"]).status_code == 200
    clock.set(clock.now() + timedelta(seconds=2))  # 10:01
    res = join(client, sign_in_new_user().headers, late["code"])
    assert res.status_code == 409 and error(res) == "invite-expired"


def test_revoked_wrong_and_malformed_codes(client, headers):  # TC-T07
    team_id = make_team(client, headers)
    made = invite(client, headers, team_id).json()
    assert client.delete(f"/api/teams/{team_id}/invites/{made['inviteId']}", headers=headers).status_code == 200
    person = sign_in_new_user().headers
    assert error(join(client, person, made["code"])) == "invite-revoked"
    assert error(join(client, person, "ZZZ-ZZZ")) == "invite-invalid"
    assert error(join(client, person, "nonsense!")) == "invite-invalid"
    assert error(join(client, person, None)) == "invite-invalid"


def test_already_a_member_does_not_use_up_the_code(client, headers):  # TC-T07
    team_id = make_team(client, headers)
    friend = join_new_user(client, team_id, headers)
    code = invite(client, headers, team_id).json()["code"]
    assert error(join(client, friend.headers, code)) == "already-member"
    assert join(client, sign_in_new_user().headers, code).status_code == 200


def test_join_attempts_are_rate_limited(client, headers):  # TC-T08
    person = sign_in_new_user().headers
    statuses = [join(client, person, "ZZZ-ZZZ").status_code for _ in range(12)]
    assert statuses[:10] == [404] * 10 and statuses[10:] == [429, 429]


def test_a_team_never_holds_more_than_twelve(client, headers):  # TC-T05
    team_id = make_team(client, headers)
    for _ in range(11):
        join_new_user(client, team_id, headers)
    assert count_members(client, headers, team_id) == 12
    res = invite(client, headers, team_id)
    assert res.status_code == 409 and error(res) == "team-full"


def test_the_last_free_seat_goes_to_one_of_two_simultaneous_joins(client, make_client, headers, engine):  # TC-T05
    team_id = make_team(client, headers)
    for _ in range(10):
        join_new_user(client, team_id, headers)
    codes = [invite(client, headers, team_id).json()["code"] for _ in range(2)]
    people = [sign_in_new_user().headers for _ in range(2)]
    clients = [make_client(), make_client()]
    barrier = threading.Barrier(2)

    def go(i):
        barrier.wait()
        return join(clients[i], people[i], codes[i])

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(go, range(2)))
    assert sorted(r.status_code for r in results) == [200, 409]
    assert [error(r) for r in results if r.status_code == 409] == ["team-full"]
    assert count_members(client, headers, team_id) == 12


def test_at_most_ten_live_codes_and_dead_ones_do_not_count(client, clock, headers):  # TC-T09
    team_id = make_team(client, headers)
    made = [invite(client, headers, team_id).json() for _ in range(10)]
    res = invite(client, headers, team_id)
    assert res.status_code == 409 and error(res) == "invite-limit"
    client.delete(f"/api/teams/{team_id}/invites/{made[0]['inviteId']}", headers=headers)  # revoked
    join(client, sign_in_new_user().headers, made[1]["code"])  # used
    assert invite(client, headers, team_id).status_code == 200
    assert invite(client, headers, team_id).status_code == 200
    assert error(invite(client, headers, team_id)) == "invite-limit"
    clock.set(clock.now() + timedelta(minutes=11))  # the rest expire (codes last 10)
    assert invite(client, headers, team_id).status_code == 200


# ---------------------------------------------------------------- who may do what


def test_members_may_invite_but_only_the_creator_removes_or_deletes_and_outsiders_see_404(client, headers):  # TC-T10, TC-011, TC-012
    team_id = make_team(client, headers)
    member = join_new_user(client, team_id, headers)
    outsider = sign_in_new_user().headers
    made = invite(client, headers, team_id).json()
    # A member may make a code of their own, but the creator's invite is not theirs to cancel (and answers like an unknown one).
    assert invite(client, member.headers, team_id).status_code == 200
    res = client.delete(f"/api/teams/{team_id}/invites/{made['inviteId']}", headers=member.headers)
    assert (res.status_code, error(res)) == (404, "invite-invalid")
    for method, path in (
        ("DELETE", f"/api/teams/{team_id}/members/{member.user_id}"),
        ("DELETE", f"/api/teams/{team_id}"),
    ):
        res = client.request(method, path, headers=member.headers)
        assert (res.status_code, error(res)) == (403, "forbidden"), (method, path)
    for method, path in (
        ("POST", f"/api/teams/{team_id}/invites"),
        ("DELETE", f"/api/teams/{team_id}/invites/{made['inviteId']}"),
        ("DELETE", f"/api/teams/{team_id}/members/{member.user_id}"),
        ("DELETE", f"/api/teams/{team_id}"),
    ):
        res = client.request(method, path, headers=outsider)
        assert (res.status_code, error(res)) == (404, "unknown-team"), (method, path)
    assert client.get(f"/api/teams/{team_id}/leaderboard", headers=outsider).status_code == 404
    assert client.post(f"/api/teams/{team_id}/leave", headers=outsider).status_code == 404
    assert client.get("/api/teams/not-a-uuid/leaderboard", headers=headers).status_code == 404


def test_a_code_made_by_a_member_brings_a_newcomer_in_once(client, headers):  # TC-001, TC-002
    team_id = make_team(client, headers)
    member = join_new_user(client, team_id, headers)
    res = invite(client, member.headers, team_id)
    body = res.json()
    assert res.status_code == 200 and body["expiresInSeconds"] == 600 and len(body["code"].replace("-", "")) == 6
    newcomer = sign_in_new_user().headers
    assert join(client, newcomer, body["code"]).status_code == 200
    assert count_members(client, headers, team_id) == 3
    res = join(client, sign_in_new_user().headers, body["code"])
    assert res.status_code == 409 and error(res) == "invite-used"


def test_a_members_code_respects_the_code_cap_and_a_full_team(client, headers):  # TC-003, TC-017
    team_id = make_team(client, headers)
    member = join_new_user(client, team_id, headers)
    for _ in range(5):
        assert invite(client, headers, team_id).status_code == 200
    for _ in range(5):
        assert invite(client, member.headers, team_id).status_code == 200
    for who in (headers, member.headers):  # the ten live codes are the whole team's, whoever made them
        res = invite(client, who, team_id)
        assert res.status_code == 409 and error(res) == "invite-limit"
    full = make_team(client, headers, "Full House")
    people = [join_new_user(client, full, headers) for _ in range(11)]
    res = invite(client, people[0].headers, full)
    assert res.status_code == 409 and error(res) == "team-full"


def test_a_member_cancels_their_own_invite_the_creator_cancels_any(client, headers):  # TC-008, TC-009, TC-010
    team_id = make_team(client, headers)
    m1, m2 = join_new_user(client, team_id, headers), join_new_user(client, team_id, headers)
    mine, theirs = invite(client, m1.headers, team_id).json(), invite(client, m2.headers, team_id).json()
    res = client.delete(f"/api/teams/{team_id}/invites/{theirs['inviteId']}", headers=m1.headers)
    assert (res.status_code, error(res)) == (404, "invite-invalid")
    unknown = client.delete(f"/api/teams/{team_id}/invites/{uuid.uuid4()}", headers=m1.headers)
    assert unknown.json() == res.json()  # someone else's invite looks like one that does not exist
    assert client.delete(f"/api/teams/{team_id}/invites/{mine['inviteId']}", headers=m1.headers).status_code == 200
    assert error(join(client, sign_in_new_user().headers, mine["code"])) == "invite-revoked"
    assert join(client, sign_in_new_user().headers, theirs["code"]).status_code == 200  # still live: m1 could not cancel it
    third = invite(client, m2.headers, team_id).json()
    assert client.delete(f"/api/teams/{team_id}/invites/{third['inviteId']}", headers=headers).status_code == 200
    assert error(join(client, sign_in_new_user().headers, third["code"])) == "invite-revoked"


def test_two_members_each_keep_one_live_code_and_cancelling_one_leaves_the_other(client, headers):  # TC-026
    team_id = make_team(client, headers)
    m1, m2 = join_new_user(client, team_id, headers), join_new_user(client, team_id, headers)
    first, other = invite(client, m1.headers, team_id).json(), invite(client, m2.headers, team_id).json()
    assert invite(client, m1.headers, team_id).status_code == 200  # the page then cancels m1's earlier code
    assert client.delete(f"/api/teams/{team_id}/invites/{first['inviteId']}", headers=m1.headers).status_code == 200
    assert error(join(client, sign_in_new_user().headers, first["code"])) == "invite-revoked"
    assert join(client, sign_in_new_user().headers, other["code"]).status_code == 200


def test_delete_needs_the_creator_to_be_alone_and_leaving_rules(client, headers, engine):  # TC-T11
    team_id = make_team(client, headers)
    member = join_new_user(client, team_id, headers)
    res = client.delete(f"/api/teams/{team_id}", headers=headers)
    assert res.status_code == 409 and error(res) == "team-not-empty"
    res = client.post(f"/api/teams/{team_id}/leave", headers=headers)
    assert res.status_code == 409 and error(res) == "creator-cannot-leave"
    assert client.post(f"/api/teams/{team_id}/leave", headers=member.headers).status_code == 200
    assert client.get("/api/teams", headers=member.headers).json()["teams"] == []
    assert client.delete(f"/api/teams/{team_id}", headers=headers).status_code == 200
    assert count(engine, "SELECT count(*) FROM teams") == 0 and count(engine, "SELECT count(*) FROM team_invites") == 0


def test_a_creator_alone_who_leaves_deletes_the_team(client, headers, engine):  # TC-T11
    team_id = make_team(client, headers)
    assert client.post(f"/api/teams/{team_id}/leave", headers=headers).status_code == 200
    assert count(engine, "SELECT count(*) FROM teams") == 0


def test_removing_a_member_frees_their_slot_at_once(client, headers):  # TC-T11
    team_id = make_team(client, headers)
    member = join_new_user(client, team_id, headers)
    for n in range(2):
        make_team(client, member.headers, f"Own team {n}")
    assert error(create(client, member.headers, "Fourth")) == "team-limit"
    assert client.delete(f"/api/teams/{team_id}/members/{member.user_id}", headers=headers).status_code == 200
    assert create(client, member.headers, "Fourth").status_code == 200
    assert client.delete(f"/api/teams/{team_id}/members/{member.user_id}", headers=headers).status_code == 404
    assert client.delete(f"/api/teams/{team_id}/members/{sign_in_new_user().user_id}", headers=headers).status_code == 404
    assert client.delete(f"/api/teams/{team_id}/members/{'x'}", headers=headers).status_code == 404


def test_deleting_a_team_frees_every_members_slot_and_its_name(client, headers):  # TC-T11
    team_id = make_team(client, headers, "Doomed")
    assert client.delete(f"/api/teams/{team_id}", headers=headers).status_code == 200
    assert me(client, headers).json()["teams"] == []
    assert client.get(f"/api/teams/{team_id}/leaderboard", headers=headers).status_code == 404


# ---------------------------------------------------------------- default team, solo


def test_default_team_can_be_switched_and_moves_on_when_it_goes(client, headers):  # TC-T12
    first, second = make_team(client, headers, "First team"), make_team(client, headers, "Second team")
    teams = {t["id"]: t for t in client.get("/api/teams", headers=headers).json()["teams"]}
    assert teams[first]["isDefault"] is True and teams[second]["isDefault"] is False
    assert client.put("/api/teams/default", json={"teamId": second}, headers=headers).status_code == 200
    listed = client.get("/api/teams", headers=headers).json()["teams"]
    assert [t["id"] for t in listed] == [second, first] and me(client, headers).json()["defaultTeamId"] == second
    assert client.delete(f"/api/teams/{second}", headers=headers).status_code == 200
    assert me(client, headers).json()["defaultTeamId"] == first


def test_default_team_must_be_one_of_mine(client, headers):  # TC-T12
    other = make_team(client, sign_in_new_user().headers, "Not mine")
    assert client.put("/api/teams/default", json={"teamId": other}, headers=headers).status_code == 404
    assert client.put("/api/teams/default", json={}, headers=headers).status_code == 400
    assert client.put("/api/teams/default", json={"teamId": "x"}, headers=headers).status_code == 404


def test_choosing_solo_is_remembered(client, headers):  # TC-T13
    assert me(client, headers).json()["soloChosen"] is False
    assert client.put("/api/me/solo", headers=headers).json() == {"ok": True}
    assert me(client, headers).json()["soloChosen"] is True


def test_team_routes_need_a_session(client):
    for method, path in (("GET", "/api/teams"), ("POST", "/api/teams"), ("POST", "/api/teams/join"), ("PUT", "/api/me/solo")):
        assert client.request(method, path, json={}).status_code == 401
