"""Email invites over HTTP: send, list, cancel, look at, accept (TC-001 to TC-038, TC-062 backend half, TC-067).

The mailer is a recording fake: nothing here reaches Resend. `token_of` reads the secret from the recorded email,
because the API never returns it.
"""
import logging
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import pytest
from sqlalchemy import text

from app.services import team_service
from app.services.mailer import MailError, NullMailer, get_mailer
from tests.api.test_teams import count, create, error, invite, join, make_team
from tests.conftest import DEFAULT_NOW, sign_in_new_user

SAM = "sam@example.com"


class RecordingMailer:
    configured = True
    name = "test"

    def __init__(self, engine=None):
        self.sent: list[tuple[str, object]] = []
        self.fail = False
        self.crash = False
        self.engine = engine
        self.invites_visible_at_send: list[int] = []

    def send_invite(self, to, message):
        if self.engine is not None:  # a second connection: only committed rows are visible to it
            with self.engine.connect() as conn:
                self.invites_visible_at_send.append(conn.execute(text("SELECT count(*) FROM team_invites WHERE kind = 'email'")).scalar())
        if self.crash:
            raise ValueError("not a MailError")
        if self.fail:
            raise MailError("boom")
        self.sent.append((to, message))

    def token(self, index=-1) -> str:
        found = re.search(r"/invite/([A-Za-z0-9_-]+)", self.sent[index][1].text)
        assert found, "the email carries no link"
        return found.group(1)


@pytest.fixture
def mailer(client, engine):
    fake = RecordingMailer(engine)
    client.app.dependency_overrides[get_mailer] = lambda: fake
    return fake


def send(client, headers, team_id, email=SAM):
    return client.post(f"/api/teams/{team_id}/invites/email", json={"email": email}, headers=headers)


def pending(client, headers, team_id):
    return client.get(f"/api/teams/{team_id}/invites/email", headers=headers)


def preview(client, headers, token):
    return client.get(f"/api/invites/{token}", headers=headers)


def accept(client, headers, token):
    return client.post(f"/api/invites/{token}/accept", headers=headers)


def add_member(client, creator, team_id, email=None):
    person = sign_in_new_user(email=email)
    res = join(client, person.headers, invite(client, creator, team_id).json()["code"])
    assert res.status_code == 200, res.text
    return person


def invited(client, headers, mailer, email=SAM, name="Study Group"):
    """A team, one invite to `email`, and the secret token from the email."""
    team_id = make_team(client, headers, name)
    assert send(client, headers, team_id, email).status_code == 200
    return team_id, mailer.token()


def live_rows(engine, where="kind = 'email'"):
    with engine.connect() as conn:
        return conn.execute(text(f"SELECT count(*) FROM team_invites WHERE {where} AND used_at IS NULL AND revoked_at IS NULL")).scalar()


# ---------------------------------------------------------------- sending (FR-1 to FR-10)


def test_the_creator_sends_an_invite_and_the_response_never_holds_the_secret(client, headers, mailer, engine):  # TC-001, TC-007
    team_id = make_team(client, headers)
    res = send(client, headers, team_id, "  Sam@Example.COM ")
    body = res.json()
    assert res.status_code == 200 and set(body) == {"inviteId", "email", "expiresAt", "expiresInSeconds", "sentBy"} and body["email"] == SAM
    assert datetime.fromisoformat(body["expiresAt"]) == DEFAULT_NOW + timedelta(days=3) and body["expiresInSeconds"] == 3 * 86400
    token = mailer.token()
    assert token not in res.text and mailer.sent[0][0] == SAM
    with engine.connect() as conn:
        row = conn.execute(text("SELECT kind, email, token_hash FROM team_invites")).one()
        everywhere = conn.execute(text("SELECT count(*) FROM team_invites t WHERE t::text LIKE :p"), {"p": f"%{token}%"}).scalar()
    assert (row.kind, row.email) == ("email", SAM)
    assert row.token_hash == team_service.hash_code(token) and row.token_hash != token and everywhere == 0


def test_the_email_is_sent_once_after_the_invite_is_committed(client, headers, mailer):  # TC-010
    send(client, headers, make_team(client, headers))
    assert len(mailer.sent) == 1 and mailer.invites_visible_at_send == [1]
    message = mailer.sent[0][1]
    assert "3 days" in message.text and "/invite/" in message.html


def test_a_plain_member_sends_an_invite_and_the_invitee_joins_through_it(client, headers, mailer, engine):  # TC-004, TC-005
    team_id = make_team(client, headers)
    lee = sign_in_new_user(name="Lee")
    assert join(client, lee.headers, invite(client, headers, team_id).json()["code"]).status_code == 200
    res = send(client, lee.headers, team_id)
    assert res.status_code == 200 and [to for to, _ in mailer.sent] == [SAM]
    with engine.connect() as conn:
        row = conn.execute(text("SELECT kind, created_by FROM team_invites WHERE kind = 'email'")).one()
    assert (row.kind, row.created_by) == ("email", lee.user_id)
    sam = sign_in_new_user(email=SAM)
    body = preview(client, sam.headers, mailer.token()).json()
    assert body["inviterName"] == "Lee" and SAM not in str(body) and "lee" not in body["inviterName"].lower().replace("lee", "")
    assert accept(client, sam.headers, mailer.token()).status_code == 200


def test_outsiders_refused_calls_use_up_none_of_the_teams_allowance(client, headers, mailer):  # TC-011, TC-019
    team_id = make_team(client, headers)
    outsider = sign_in_new_user().headers
    for n in range(25):  # past every limit: 5 per address, 20 per team, 30 per sender
        res = send(client, outsider, team_id, f"p{n}@example.com")
        assert res.status_code == 404 and error(res) == "unknown-team"
    assert pending(client, outsider, team_id).status_code == 404
    assert mailer.sent == []
    assert send(client, headers, team_id).status_code == 200


def test_someone_outside_the_team_gets_unknown_team_and_a_stranger_gets_401(client, headers, mailer):  # TC-003
    team_id = make_team(client, headers)
    res = send(client, sign_in_new_user().headers, team_id)
    assert res.status_code == 404 and error(res) == "unknown-team"
    assert send(client, {}, team_id).status_code == 401
    assert mailer.sent == []


@pytest.mark.parametrize("bad", ["", "   ", "sam@", "sam", "a b@c.com", "x" * 321 + "@example.com", 123, None, ["a@b.co"]])
def test_bad_addresses_are_refused_and_nothing_is_stored_or_sent(client, headers, mailer, engine, bad):  # TC-005
    team_id = make_team(client, headers)
    res = send(client, headers, team_id, bad)
    assert res.status_code == 400 and res.json()["error"] == "bad-request" and res.json()["message"] == "Enter a valid email address."
    assert mailer.sent == [] and live_rows(engine) == 0


def test_a_missing_email_field_is_a_bad_request(client, headers, mailer):  # TC-005
    team_id = make_team(client, headers)
    res = client.post(f"/api/teams/{team_id}/invites/email", json={}, headers=headers)
    assert res.status_code == 400 and res.json()["error"] == "bad-request"


def test_a_failed_send_revokes_the_invite_and_answers_502(client, headers, mailer, engine):  # TC-011
    team_id = make_team(client, headers)
    mailer.fail = True
    res = send(client, headers, team_id)
    assert res.status_code == 502 and res.json()["error"] == "email-failed" and "No invite was made" in res.json()["message"]
    assert live_rows(engine) == 0 and pending(client, headers, team_id).json() == {"invites": []}
    with engine.connect() as conn:
        assert conn.execute(text("SELECT revoked_at IS NOT NULL FROM team_invites")).scalar() is True


def test_any_failure_while_sending_revokes_the_invite_too(client, headers, mailer, engine):  # TC-011
    team_id = make_team(client, headers)
    mailer.crash = True  # not a MailError: still no live invite may be left with nobody holding its link
    res = send(client, headers, team_id)
    assert res.status_code == 502 and res.json()["error"] == "email-failed"
    assert live_rows(engine) == 0 and pending(client, headers, team_id).json() == {"invites": []}


def test_without_email_set_up_the_answer_is_503_nothing_is_stored_and_codes_still_work(client, headers, engine):  # TC-012
    client.app.dependency_overrides[get_mailer] = lambda: NullMailer()
    team_id = make_team(client, headers)
    res = send(client, headers, team_id)
    assert res.status_code == 503 and res.json()["error"] == "email-unavailable"
    assert live_rows(engine, "true") == 0
    assert invite(client, headers, team_id).status_code == 200


def test_inviting_an_address_again_replaces_its_live_invite(client, headers, mailer, engine):  # TC-013
    team_id = make_team(client, headers)
    send(client, headers, team_id)
    first = mailer.token()
    send(client, headers, team_id)
    second = mailer.token()
    friend = sign_in_new_user(email=SAM).headers
    res = preview(client, friend, first)
    assert res.status_code == 409 and error(res) == "invite-revoked"
    assert preview(client, friend, second).status_code == 200
    assert live_rows(engine) == 1


def test_inviting_again_after_the_first_expired_works(client, headers, mailer, clock, engine):  # TC-014
    team_id = make_team(client, headers)
    send(client, headers, team_id)
    old = mailer.token()
    clock.set(DEFAULT_NOW + timedelta(days=4))
    assert send(client, headers, team_id).status_code == 200
    friend = sign_in_new_user(email=SAM).headers
    assert error(preview(client, friend, old)) == "invite-revoked"
    assert preview(client, friend, mailer.token()).status_code == 200
    assert live_rows(engine) == 1


def test_a_current_member_cannot_be_invited_and_nothing_is_sent(client, headers, mailer, engine):  # TC-015
    team_id = make_team(client, headers)
    add_member(client, headers, team_id, email="lee@example.com")
    res = send(client, headers, team_id, "LEE@example.com")
    assert res.status_code == 409 and error(res) == "already-member"
    assert mailer.sent == [] and live_rows(engine) == 0


def test_the_live_invite_cap_is_shared_with_codes_and_expired_or_cancelled_ones_do_not_count(client, headers, mailer):  # TC-016
    team_id = make_team(client, headers)
    code_ids = [invite(client, headers, team_id).json()["inviteId"] for _ in range(6)]
    for n in range(4):
        assert send(client, headers, team_id, f"p{n}@example.com").status_code == 200
    res = send(client, headers, team_id, "eleventh@example.com")
    assert res.status_code == 409 and error(res) == "invite-limit"
    assert client.delete(f"/api/teams/{team_id}/invites/{code_ids[0]}", headers=headers).status_code == 200
    assert send(client, headers, team_id, "eleventh@example.com").status_code == 200


def test_replacing_an_invite_works_even_at_the_cap(client, headers, mailer):  # TC-016
    team_id = make_team(client, headers)
    for n in range(10):
        assert send(client, headers, team_id, f"p{n}@example.com").status_code == 200
    assert send(client, headers, team_id, "p0@example.com").status_code == 200  # replaces, so still 10 live
    assert error(send(client, headers, team_id, "new@example.com")) == "invite-limit"


def test_a_full_team_refuses_invites(client, headers, mailer):  # TC-017
    team_id = make_team(client, headers)
    for n in range(11):
        add_member(client, headers, team_id)
    res = send(client, headers, team_id)
    assert res.status_code == 409 and error(res) == "team-full" and mailer.sent == []


def test_two_sends_at_the_cap_let_exactly_one_through(client, make_client, headers, mailer, engine):  # TC-018
    team_id = make_team(client, headers)
    for n in range(9):
        send(client, headers, team_id, f"p{n}@example.com")
    clients = [make_client(), make_client()]
    for c in clients:
        c.app.dependency_overrides[get_mailer] = lambda: mailer
    barrier = threading.Barrier(2)

    def go(i):
        barrier.wait()
        return send(clients[i], headers, team_id, f"race{i}@example.com").status_code

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(go, range(2))) == [200, 409]
    assert live_rows(engine) == 10


def test_an_address_gets_five_invites_a_day_from_all_teams_together_and_the_count_survives(client, headers, mailer, clock):  # TC-019
    first = make_team(client, headers, "First Team")
    second = make_team(client, headers, "Second Team")
    for n in range(5):
        assert send(client, headers, first if n < 3 else second).status_code == 200
    for team_id in (first, second):
        res = send(client, headers, team_id)
        assert res.status_code == 429 and res.json()["error"] == "rate-limited" and "tomorrow" in res.json()["message"]
    clock.set(DEFAULT_NOW + timedelta(days=1))
    assert send(client, headers, first).status_code == 200


def test_a_team_sends_twenty_a_day_and_refusals_count_too(client, headers, mailer):  # TC-019
    team_id = make_team(client, headers)
    statuses = [send(client, headers, team_id, f"p{n}@example.com").status_code for n in range(21)]
    assert statuses[:10] == [200] * 10 and statuses[10:20] == [409] * 10  # the cap of 10 live invites, but each try counted
    assert statuses[20] == 429


def test_a_sender_has_one_daily_allowance_across_all_their_teams(client, headers, mailer):  # TC-019
    teams = [make_team(client, headers, f"Team {n}") for n in range(3)]
    statuses = [send(client, headers, teams[min(n // 10, 2)], f"p{n}@example.com").status_code for n in range(31)]
    assert statuses[:30] == [200] * 30 and statuses[30] == 429  # three teams, each under its own limit, one sender


def test_failed_sends_still_count_against_an_address(client, headers, mailer):  # TC-020
    team_id = make_team(client, headers)
    mailer.fail = True
    assert [send(client, headers, team_id).status_code for _ in range(5)] == [502] * 5
    mailer.fail = False
    assert send(client, headers, team_id).status_code == 429


def test_the_creator_sees_only_open_email_invites(client, headers, mailer, clock):  # TC-021
    team_id = make_team(client, headers)
    send(client, headers, team_id, "a@example.com")
    send(client, headers, team_id, "b@example.com")
    invite(client, headers, team_id)  # a code is not listed
    send(client, headers, team_id, "used@example.com")
    accept(client, sign_in_new_user(email="used@example.com").headers, mailer.token())
    send(client, headers, team_id, "gone@example.com")
    gone_id = next(i["inviteId"] for i in pending(client, headers, team_id).json()["invites"] if i["email"] == "gone@example.com")
    client.delete(f"/api/teams/{team_id}/invites/{gone_id}", headers=headers)
    listed = pending(client, headers, team_id).json()["invites"]
    assert sorted(i["email"] for i in listed) == ["a@example.com", "b@example.com"]  # the frozen clock gives them one timestamp
    assert set(listed[0]) == {"inviteId", "email", "expiresAt", "expiresInSeconds", "sentBy"} and all(mailer.token(i) not in str(listed) for i in range(len(mailer.sent)))
    clock.set(DEFAULT_NOW + timedelta(days=3))
    assert pending(client, headers, team_id).json() == {"invites": []}


def test_a_member_lists_only_their_own_pending_invites_and_the_creator_lists_all(client, headers, mailer):  # TC-006, TC-007
    team_id = make_team(client, headers)
    m1, m2 = add_member(client, headers, team_id), add_member(client, headers, team_id)
    send(client, m1.headers, team_id, "a@example.com")
    send(client, m2.headers, team_id, "b@example.com")
    send(client, headers, team_id, "c@example.com")
    emails = lambda who: [i["email"] for i in pending(client, who, team_id).json()["invites"]]  # noqa: E731
    assert emails(m1.headers) == ["a@example.com"] and emails(m2.headers) == ["b@example.com"]
    assert sorted(emails(headers)) == ["a@example.com", "b@example.com", "c@example.com"]  # one frozen timestamp: no order to rely on
    assert pending(client, sign_in_new_user().headers, team_id).status_code == 404


def test_cancelling_an_invite_kills_its_link_and_a_member_cancels_only_their_own(client, headers, mailer):  # TC-008, TC-009, TC-010
    team_id, token = invited(client, headers, mailer)
    invite_id = pending(client, headers, team_id).json()["invites"][0]["inviteId"]
    lee = add_member(client, headers, team_id)
    res = client.delete(f"/api/teams/{team_id}/invites/{invite_id}", headers=lee.headers)
    assert (res.status_code, error(res)) == (404, "invite-invalid")  # the creator's invite is not Lee's to cancel
    sam = sign_in_new_user(email=SAM)
    assert preview(client, sam.headers, token).status_code == 200
    assert client.delete(f"/api/teams/{team_id}/invites/{invite_id}", headers=headers).status_code == 200
    res = preview(client, sam.headers, token)
    assert res.status_code == 409 and error(res) == "invite-revoked"
    assert pending(client, headers, team_id).json() == {"invites": []}
    send(client, lee.headers, team_id, "lee-sent@example.com")
    own_id = pending(client, lee.headers, team_id).json()["invites"][0]["inviteId"]
    assert client.delete(f"/api/teams/{team_id}/invites/{own_id}", headers=lee.headers).status_code == 200
    assert pending(client, headers, team_id).json() == {"invites": []}


def test_members_invites_share_the_teams_caps_and_limits(client, headers, mailer):  # TC-017, TC-018
    team_id = make_team(client, headers)
    lee = add_member(client, headers, team_id)
    for n in range(5):
        assert send(client, headers, team_id, f"c{n}@example.com").status_code == 200
        assert send(client, lee.headers, team_id, f"m{n}@example.com").status_code == 200
    for who in (headers, lee.headers):  # ten live invites between them
        res = send(client, who, team_id, "one-more@example.com")
        assert res.status_code == 409 and error(res) == "invite-limit"
    team_two = make_team(client, headers, "Second Team")
    ben = add_member(client, headers, team_two)
    statuses = [send(client, ben.headers, team_two, f"b{n}@example.com").status_code for n in range(11)]
    assert statuses[:10] == [200] * 10 and statuses[10] == 409
    for n in range(10):  # the teams' 20 a day: the first team has had 11 tries, the second 11 (refusals count)
        send(client, headers, team_id, f"x{n}@example.com")
    res = send(client, lee.headers, team_id, "late@example.com")
    assert res.status_code == 429 and error(res) == "rate-limited"


def test_a_second_member_inviting_the_same_address_replaces_the_first_members_invite(client, headers, mailer, engine):  # TC-030
    team_id = make_team(client, headers)
    m1, m2 = add_member(client, headers, team_id), add_member(client, headers, team_id)
    assert send(client, m1.headers, team_id).status_code == 200
    first = mailer.token()
    assert send(client, m2.headers, team_id).status_code == 200
    second = mailer.token()
    assert [i["email"] for i in pending(client, m1.headers, team_id).json()["invites"]] == []
    assert [i["email"] for i in pending(client, m2.headers, team_id).json()["invites"]] == [SAM]
    assert live_rows(engine) == 1
    sam = sign_in_new_user(email=SAM)
    assert error(accept(client, sam.headers, first)) == "invite-revoked"
    assert accept(client, sam.headers, second).status_code == 200


# ---------------------------------------------------------------- who sent it (FR-9) and what refusals say (FR-13)


def test_each_pending_invite_says_who_sent_it_by_name_or_a_neutral_label_never_an_email(client, headers, mailer):  # TC-020
    team_id = make_team(client, headers)
    asha = sign_in_new_user(name="Asha", email="asha.secret@example.com")
    nameless = sign_in_new_user(email="nameless.secret@example.com")
    for person in (asha, nameless):
        assert join(client, person.headers, invite(client, headers, team_id).json()["code"]).status_code == 200
    created = send(client, asha.headers, team_id, "a@example.com").json()
    send(client, nameless.headers, team_id, "b@example.com")
    assert created["sentBy"] == "Asha"
    listed = pending(client, headers, team_id)
    by_email = {i["email"]: i["sentBy"] for i in listed.json()["invites"]}
    assert by_email == {"a@example.com": "Asha", "b@example.com": f"Player {str(nameless.user_id)[:4]}"}
    assert "secret" not in listed.text and "secret" not in str(created)  # no part of any sender's address
    assert pending(client, asha.headers, team_id).json()["invites"][0]["sentBy"] == "Asha"


def test_refused_links_tell_people_to_ask_whoever_invited_them_not_the_creator(client, headers, mailer, clock):  # TC-028
    team_id, token = invited(client, headers, mailer)
    sam = sign_in_new_user(email=SAM).headers
    clock.set(DEFAULT_NOW + timedelta(days=3))
    expired = preview(client, sam, token)
    clock.set(DEFAULT_NOW)
    invite_id = pending(client, headers, team_id).json()["invites"][0]["inviteId"]
    client.delete(f"/api/teams/{team_id}/invites/{invite_id}", headers=headers)
    revoked = preview(client, sam, token)
    team_two, token_two = invited(client, headers, mailer, email="used@example.com", name="Other Team")
    accept(client, sign_in_new_user(email="used@example.com").headers, token_two)
    used = accept(client, sam, token_two)
    for res, code in ((expired, "invite-expired"), (revoked, "invite-revoked"), (used, "invite-used")):
        assert (res.status_code, error(res)) == (409, code)
        assert "person who invited you" in res.json()["message"] and "creator" not in res.json()["message"]


# ---------------------------------------------------------------- a member's invites end with their membership (FR-7)


def _two_live_invites_by(client, member, team_id, mailer):
    """A live code and a live email invite by `member`; returns (code, email token)."""
    code = invite(client, member.headers, team_id).json()["code"]
    assert send(client, member.headers, team_id).status_code == 200
    return code, mailer.token()


def _assert_dead(client, code, token):
    res = join(client, sign_in_new_user().headers, code)
    assert (res.status_code, error(res)) == (409, "invite-revoked")
    res = accept(client, sign_in_new_user(email=SAM).headers, token)
    assert (res.status_code, error(res)) == (409, "invite-revoked")


def test_leaving_cancels_the_leavers_live_invites_and_nobody_elses(client, headers, mailer, engine):  # TC-014
    team_id = make_team(client, headers)
    lee, kim = add_member(client, headers, team_id), add_member(client, headers, team_id)
    kims_code = invite(client, kim.headers, team_id).json()["code"]
    creators = send(client, headers, team_id, "creator-sent@example.com").status_code == 200
    lees_code, lees_token = _two_live_invites_by(client, lee, team_id, mailer)
    assert creators and client.post(f"/api/teams/{team_id}/leave", headers=lee.headers).status_code == 200
    _assert_dead(client, lees_code, lees_token)
    assert live_rows(engine, f"created_by = '{kim.user_id}'") == 1 and live_rows(engine, f"created_by = '{lee.user_id}'") == 0
    assert live_rows(engine, "kind = 'email' AND email = 'creator-sent@example.com'") == 1
    assert join(client, sign_in_new_user().headers, kims_code).status_code == 200


def test_removal_cancels_the_removed_members_invites_in_that_team_only(client, headers, mailer, engine):  # TC-015
    team_id, other_team = make_team(client, headers), make_team(client, headers, "Other Team")
    lee = add_member(client, headers, team_id)
    assert join(client, lee.headers, invite(client, headers, other_team).json()["code"]).status_code == 200
    elsewhere = invite(client, lee.headers, other_team).json()["code"]
    code, token = _two_live_invites_by(client, lee, team_id, mailer)
    assert client.delete(f"/api/teams/{team_id}/members/{lee.user_id}", headers=headers).status_code == 200
    _assert_dead(client, code, token)
    assert live_rows(engine, f"created_by = '{lee.user_id}'") == 1  # the code in the other team lives on
    assert join(client, sign_in_new_user().headers, elsewhere).status_code == 200


def test_a_leave_that_fails_halfway_cancels_nothing(client, headers, mailer, engine, monkeypatch):  # TC-016
    team_id = make_team(client, headers)
    lee = add_member(client, headers, team_id)
    code, token = _two_live_invites_by(client, lee, team_id, mailer)

    def boom(*_args, **_kwargs):
        raise RuntimeError("the database went away")

    monkeypatch.setattr(team_service, "_ensure_default", boom)
    assert client.post(f"/api/teams/{team_id}/leave", headers=lee.headers).status_code == 500
    monkeypatch.undo()
    assert live_rows(engine, f"created_by = '{lee.user_id}'") == 2  # the revocation was rolled back with the failed leave
    assert preview(client, sign_in_new_user(email=SAM).headers, token).status_code == 200
    assert join(client, sign_in_new_user().headers, code).status_code == 200


def test_inviting_while_leaving_never_leaves_a_live_invite_behind(client, make_client, headers, mailer, engine):  # TC-016
    team_id = make_team(client, headers)
    clients = [make_client(), make_client()]
    for _ in range(8):  # a race: repeat it, so a lock-order mistake shows up as a deadlock (500) rather than by luck
        lee = add_member(client, headers, team_id)
        barrier = threading.Barrier(2)

        def go(i):
            barrier.wait()
            return invite(clients[0], lee.headers, team_id) if i == 0 else clients[1].post(f"/api/teams/{team_id}/leave", headers=lee.headers)

        with ThreadPoolExecutor(2) as pool:
            made, left = list(pool.map(go, range(2)))
        assert left.status_code == 200 and made.status_code in (200, 404)  # the invite came first, or the leave did
        assert live_rows(engine, f"created_by = '{lee.user_id}'") == 0


# ---------------------------------------------------------------- looking at and accepting (FR-11 to FR-16)


def test_the_invited_person_sees_the_team_and_who_invited_them(client, headers, mailer):  # TC-023
    team_id, token = invited(client, headers, mailer, name="Word Wizards")
    res = preview(client, sign_in_new_user(email=SAM).headers, token)
    body = res.json()
    assert res.status_code == 200 and set(body) == {"teamName", "inviterName", "memberCount", "maxMembers", "expiresAt", "expiresInSeconds"}
    assert (body["teamName"], body["memberCount"], body["maxMembers"], body["expiresInSeconds"]) == ("Word Wizards", 1, 12, 3 * 86400)


def test_another_account_is_told_the_invite_is_for_another_email_without_the_address_and_can_still_not_use_it(client, headers, mailer, engine):  # TC-024
    _, token = invited(client, headers, mailer)
    stranger = sign_in_new_user(email="eve@example.com").headers
    for call in (preview, accept):
        res = call(client, stranger, token)
        assert res.status_code == 403 and error(res) == "invite-wrong-account"
        assert "sam" not in res.text.lower() and "example.com" not in res.text
    assert live_rows(engine) == 1
    assert accept(client, sign_in_new_user(email=SAM).headers, token).status_code == 200


def test_the_address_match_ignores_case(client, headers, mailer):  # TC-025
    team_id = make_team(client, headers)
    send(client, headers, team_id, "SAM@Example.com")
    assert preview(client, sign_in_new_user(email="sam@example.com").headers, mailer.token()).status_code == 200


def test_accepting_makes_a_member_marks_the_invite_used_and_lists_the_person_on_the_board(client, headers, mailer, engine):  # TC-026
    team_id, token = invited(client, headers, mailer)
    sam = sign_in_new_user(email=SAM, name="Sam")
    res = accept(client, sam.headers, token)
    body = res.json()
    assert res.status_code == 200 and body["id"] == team_id and body["isCreator"] is False and body["isDefault"] is True
    assert body["memberCount"] == 2
    with engine.connect() as conn:
        used = conn.execute(text("SELECT used_at IS NOT NULL AND used_by IS NOT NULL FROM team_invites")).scalar()
        role = conn.execute(text("SELECT role FROM team_members WHERE user_id = :u"), {"u": sam.user_id}).scalar()
    assert used is True and role == "member"
    board = client.get(f"/api/teams/{team_id}/leaderboard", headers=headers).json()
    assert "Sam" in str(board)
    assert pending(client, headers, team_id).json() == {"invites": []}


def test_a_second_accept_says_used_and_adds_nobody(client, headers, mailer):  # TC-027
    team_id, token = invited(client, headers, mailer)
    sam = sign_in_new_user(email=SAM).headers
    accept(client, sam, token)
    for who in (sam, headers):
        res = accept(client, who, token)
        assert res.status_code == 409 and error(res) in ("invite-used", "invite-wrong-account")
    assert error(preview(client, sam, token)) == "invite-used"
    assert next(t["memberCount"] for t in client.get("/api/teams", headers=headers).json()["teams"] if t["id"] == team_id) == 2


def test_two_accepts_at_once_join_exactly_once(client, make_client, headers, mailer, engine):  # TC-028
    team_id, token = invited(client, headers, mailer)
    sam = sign_in_new_user(email=SAM).headers
    clients = [make_client(), make_client()]
    barrier = threading.Barrier(2)

    def go(i):
        barrier.wait()
        return accept(clients[i], sam, token).status_code

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(go, range(2))) == [200, 409]
    assert count(engine, f"SELECT count(*) FROM team_members WHERE team_id = '{team_id}'") == 2


@pytest.mark.parametrize("token", ["x" * 43, "abc", "x" * 5000, "not a token!", "A" * 19])
def test_a_token_that_is_not_ours_is_invalid(client, headers, token):  # TC-029
    for call in (preview, accept):
        res = call(client, headers, token)
        assert res.status_code == 404 and error(res) == "invite-invalid"


def test_a_stranger_without_a_session_gets_401(client, headers, mailer):  # TC-029
    _, token = invited(client, headers, mailer)
    assert preview(client, {}, token).status_code == 401 and accept(client, {}, token).status_code == 401


def test_the_invite_works_until_exactly_three_days_have_passed(client, headers, mailer, clock):  # TC-006, TC-030
    _, token = invited(client, headers, mailer)
    sam = sign_in_new_user(email=SAM).headers
    clock.set(DEFAULT_NOW + timedelta(days=3) - timedelta(seconds=1))
    assert preview(client, sam, token).json()["expiresInSeconds"] == 1
    clock.set(DEFAULT_NOW + timedelta(days=3))
    for call in (preview, accept):
        res = call(client, sam, token)
        assert res.status_code == 409 and error(res) == "invite-expired"
    clock.set(DEFAULT_NOW + timedelta(days=3, seconds=1))
    assert error(accept(client, sam, token)) == "invite-expired"


def test_accepting_one_second_before_the_end_still_joins(client, headers, mailer, clock):  # TC-006
    _, token = invited(client, headers, mailer)
    clock.set(DEFAULT_NOW + timedelta(days=3) - timedelta(seconds=1))
    assert accept(client, sign_in_new_user(email=SAM).headers, token).status_code == 200


def test_deleting_the_team_makes_the_link_invalid(client, headers, mailer):  # TC-032
    team_id, token = invited(client, headers, mailer)
    assert client.delete(f"/api/teams/{team_id}", headers=headers).status_code == 200
    res = accept(client, sign_in_new_user(email=SAM).headers, token)
    assert res.status_code == 404 and error(res) == "invite-invalid"


def test_someone_already_in_the_team_is_told_so_and_the_invite_stays_unused(client, headers, mailer, engine):  # TC-033
    team_id, token = invited(client, headers, mailer)
    sam = sign_in_new_user(email=SAM)
    join(client, sam.headers, invite(client, headers, team_id).json()["code"])
    for call in (preview, accept):
        res = call(client, sam.headers, token)
        assert res.status_code == 409 and error(res) == "already-member"
    assert live_rows(engine, "kind = 'email'") == 1


def test_a_team_that_filled_up_refuses_the_accept_and_the_invite_works_when_a_place_frees(client, headers, mailer, engine):  # TC-034
    team_id = make_team(client, headers)
    for _ in range(10):
        add_member(client, headers, team_id)
    send(client, headers, team_id)
    token = mailer.token()
    last = add_member(client, headers, team_id)  # 12 now
    sam = sign_in_new_user(email=SAM).headers
    res = accept(client, sam, token)
    assert res.status_code == 409 and error(res) == "team-full" and live_rows(engine) == 1
    assert client.delete(f"/api/teams/{team_id}/members/{last.user_id}", headers=headers).status_code == 200
    assert accept(client, sam, token).status_code == 200


def test_someone_in_three_teams_cannot_accept_and_the_invite_stays_unused(client, headers, mailer, engine):  # TC-035
    _, token = invited(client, headers, mailer)
    sam = sign_in_new_user(email=SAM).headers
    for n in range(3):
        make_team(client, sam, f"Sam team {n}")
    res = accept(client, sam, token)
    assert res.status_code == 409 and error(res) == "team-limit" and live_rows(engine) == 1


def test_accept_attempts_are_limited_per_person_and_per_address(client, headers, mailer):  # TC-036
    one = sign_in_new_user().headers
    assert [accept(client, one, "x" * 43).status_code for _ in range(10)] == [404] * 10
    assert accept(client, one, "x" * 43).status_code == 429
    for _ in range(2):  # the 30 per address are shared by everyone behind it
        other = sign_in_new_user().headers
        assert [accept(client, other, "x" * 43).status_code for _ in range(10)] == [404] * 10
    assert accept(client, sign_in_new_user().headers, "x" * 43).status_code == 429


def test_wrong_account_attempts_count_toward_the_limit(client, headers, mailer):  # TC-036
    _, token = invited(client, headers, mailer)
    eve = sign_in_new_user(email="eve@example.com").headers
    assert [accept(client, eve, token).status_code for _ in range(10)] == [403] * 10
    assert accept(client, eve, token).status_code == 429


def test_a_removed_member_cannot_come_back_with_the_old_link_but_can_be_invited_again(client, headers, mailer):  # TC-037, TC-038
    team_id, token = invited(client, headers, mailer)
    sam = sign_in_new_user(email=SAM)
    accept(client, sam.headers, token)
    assert client.delete(f"/api/teams/{team_id}/members/{sam.user_id}", headers=headers).status_code == 200
    assert error(accept(client, sam.headers, token)) == "invite-used"
    assert send(client, headers, team_id).status_code == 200
    assert accept(client, sam.headers, mailer.token()).status_code == 200


# ---------------------------------------------------------------- the two kinds stay apart (TC-067) and the secret stays out of logs (TC-062)


def test_an_emailed_token_is_not_a_join_code_and_a_join_code_is_not_a_link(client, headers, mailer):  # TC-067
    team_id, token = invited(client, headers, mailer)
    sam = sign_in_new_user(email=SAM).headers
    res = join(client, sam, token)
    assert res.status_code == 404 and error(res) == "invite-invalid"
    code = invite(client, headers, team_id).json()["code"].replace("-", "")
    assert error(preview(client, sam, code)) == "invite-invalid" and error(accept(client, sam, code)) == "invite-invalid"
    assert join(client, sam, code).status_code == 200  # the code itself still works


def test_a_refused_request_logs_the_route_and_never_the_token(client, caplog):  # TC-062
    caplog.set_level(logging.INFO)
    secret = "SECRET-token_value-0123456789abcdefghijklmnop"
    assert preview(client, {}, secret).status_code == 401
    ours = " ".join(r.getMessage() for r in caplog.records if r.name == "english_tutor")  # not the test client's own httpx log
    assert "/api/invites/{token}" in ours and "SECRET-token" not in ours
