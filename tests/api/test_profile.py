"""Settings: change the name and username, delete the account (profile-settings)."""
from sqlalchemy import text

from tests.api.conftest import me
from tests.api.test_teams import join_new_user, make_team
from tests.conftest import sign_in_new_user


def patch(client, headers, **body):
    return client.patch("/api/me/profile", json=body, headers=headers)


def test_a_new_user_has_no_username(client, headers):
    assert me(client, headers).json()["user"]["username"] is None


def test_name_and_username_are_saved_and_the_email_is_not_touched(client, headers):
    before = me(client, headers).json()["user"]
    res = patch(client, headers, name="  Mahip   Adhikari ", username="@Mahip_A", email="evil@example.com")
    assert res.status_code == 200
    user = res.json()["user"]
    assert user["name"] == "Mahip Adhikari" and user["username"] == "mahip_a" and user["email"] == before["email"]
    assert me(client, headers).json()["user"]["username"] == "mahip_a"


def test_a_username_someone_else_has_is_refused_in_any_case(client, headers):
    assert patch(client, sign_in_new_user().headers, name="A", username="taken_one").status_code == 200
    res = patch(client, headers, name="B", username="TAKEN_ONE")
    assert res.status_code == 409 and res.json()["error"] == "username-taken"
    assert me(client, headers).json()["user"]["username"] is None


def test_keeping_your_own_username_is_not_a_clash(client, headers):
    assert patch(client, headers, name="A", username="mine_1").status_code == 200
    assert patch(client, headers, name="A2", username="mine_1").status_code == 200


def test_no_username_in_the_request_leaves_it_alone(client, headers):
    patch(client, headers, name="A", username="mine_1")
    assert patch(client, headers, name="B").json()["user"]["username"] == "mine_1"


def test_bad_input_is_a_400(client, headers):
    for body in ({"name": ""}, {"name": "   "}, {"name": "x" * 51}, {"name": "<b>"}, {"name": 5},
                 {"name": "Ok", "username": "ab"}, {"name": "Ok", "username": "has space"}, {"name": "Ok", "username": "a" * 21}):
        res = patch(client, headers, **body)
        assert res.status_code == 400 and res.json()["error"] == "bad-request", body


def test_it_needs_a_session(client):
    assert client.patch("/api/me/profile", json={"name": "A"}).status_code == 401
    assert client.delete("/api/me").status_code == 401


def test_delete_account_removes_everything_and_ends_the_session(client, headers, engine):
    res = client.delete("/api/me", headers=headers)
    assert res.status_code == 200 and res.json() == {"ok": True}
    assert me(client, headers).status_code == 401
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM users")).scalar() == 0
        assert conn.execute(text("SELECT count(*) FROM players")).scalar() == 0


def test_delete_account_frees_the_username(client, headers):
    patch(client, headers, name="A", username="gone_soon")
    client.delete("/api/me", headers=headers)
    assert patch(client, sign_in_new_user().headers, name="B", username="gone_soon").status_code == 200


def test_a_creator_with_members_cannot_delete_until_the_team_is_empty(client, headers):
    team_id = make_team(client, headers)
    join_new_user(client, team_id, headers)
    res = client.delete("/api/me", headers=headers)
    assert res.status_code == 409 and res.json()["error"] == "team-not-empty"
    assert me(client, headers).status_code == 200


def test_a_member_can_delete_and_the_team_stays(client, headers):
    team_id = make_team(client, headers)
    member = join_new_user(client, team_id, headers)
    assert client.delete("/api/me", headers=member.headers).status_code == 200
    assert [t["id"] for t in me(client, headers).json()["teams"]] == [team_id]


def test_a_lone_creator_takes_their_team_with_them(client, headers, engine):
    make_team(client, headers)
    assert client.delete("/api/me", headers=headers).status_code == 200
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM teams")).scalar() == 0
