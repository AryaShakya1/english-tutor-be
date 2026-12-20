"""The team activity feed's table, recording, and who sees it (TC-001 to TC-008, TC-010 to TC-017)."""
import pytest
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.db.models import Team, TeamEvent, User
from app.db.session import get_engine
from app.db.models import Game
from app.services import team_event_service
from app.domain.clock import next_daily_at
from tests.api.conftest import DAILY_WORD, TODAY, guess, start, wrong_words
from tests.api.test_boards import play, team_of
from tests.api.test_checkin import add_game, joined_on
from tests.api.test_crossword import BLANK, PUZZLE, SOLUTION, check as cw_check, hint as cw_hint, open_cells, put as cw_put
from tests.api.test_email_invites import accept, mailer, send  # noqa: F401  (the mailer fixture)
from tests.api.test_teams import invite, join, make_team
from tests.conftest import DEFAULT_NOW, sign_in_new_user


def add_event(team_id, user_id, kind="word", ref="", detail=None):
    with Session(get_engine()) as s:
        s.add(TeamEvent(team_id=team_id, user_id=user_id, kind=kind, ref=ref, detail=detail or {}))
        s.commit()


def events(team_id=None):
    with Session(get_engine()) as s:
        rows = s.query(TeamEvent).order_by(TeamEvent.id)
        if team_id is not None:
            rows = rows.filter(TeamEvent.team_id == team_id)
        return [(str(e.team_id), str(e.user_id), e.kind, e.ref, e.detail) for e in rows]


def of_kind(kind, team_id=None):
    return [e for e in events(team_id) if e[2] == kind]


def test_the_table_has_its_columns_and_indexes(engine):  # TC-001
    insp = inspect(engine)
    assert {c["name"] for c in insp.get_columns("team_events")} == {"id", "team_id", "user_id", "kind", "detail", "ref", "created_at"}
    uniques = [u for u in insp.get_unique_constraints("team_events")]
    assert any(u["column_names"] == ["team_id", "kind", "user_id", "ref"] for u in uniques)
    assert any(i["name"] == "ix_team_events_team_created" for i in insp.get_indexes("team_events"))


def test_an_unknown_kind_is_refused(client):  # TC-001
    owner = sign_in_new_user(name="Owner")
    team_id, _ = team_of(client, owner)
    with pytest.raises(IntegrityError):
        add_event(team_id, owner.user_id, kind="rank")


def test_the_same_thing_twice_is_one_row_in_the_table(client):  # TC-001
    owner = sign_in_new_user(name="Owner")
    team_id, _ = team_of(client, owner)
    add_event(team_id, owner.user_id, ref="g1")
    with pytest.raises(IntegrityError):
        add_event(team_id, owner.user_id, ref="g1")


def test_events_go_with_their_team_and_their_user(client, engine):  # TC-002
    owner = sign_in_new_user(name="Owner")
    team_a, (ann,) = team_of(client, owner, "Ann")
    other = sign_in_new_user(name="Other")
    team_b = make_team(client, other.headers, "Other Group")
    add_event(team_a, ann.user_id, ref="1")
    add_event(team_a, owner.user_id, ref="2")
    add_event(team_b, other.user_id, ref="3")
    with Session(get_engine()) as s:
        s.execute(text("DELETE FROM users WHERE id = :u"), {"u": ann.user_id})
        s.commit()
    assert [e[3] for e in events(team_a) if e[2] == "word"] == ["2"]  # Ann's event went with Ann
    with Session(get_engine()) as s:
        s.execute(text("DELETE FROM teams WHERE id = :t"), {"t": team_a})
        s.commit()
    assert events(team_a) == []
    assert [e[3] for e in events(team_b) if e[2] == "word"] == ["3"]


# ---------------------------------------------------------------- recording


def two_teams_with(client, person):
    """`person` is a member of two teams; returns their ids and the two creators."""
    a_owner, b_owner = sign_in_new_user(name="A owner"), sign_in_new_user(name="B owner")
    a = make_team(client, a_owner.headers, "Team A")
    b = make_team(client, b_owner.headers, "Team B")
    for team, owner in ((a, a_owner), (b, b_owner)):
        assert join(client, person.headers, invite(client, owner.headers, team).json()["code"]).status_code == 200
    return a, b


def test_a_won_daily_word_is_recorded_in_each_team_without_the_word(client):  # TC-003, TC-005
    ann = sign_in_new_user(name="Ann")
    a, b = two_teams_with(client, ann)
    game = play(client, ann, wrong=2)
    for team in (a, b):
        rows = [e for e in of_kind("word", team) if e[1] == str(ann.user_id)]
        assert rows == [(team, str(ann.user_id), "word", game, {"won": True, "guesses": 3})]
    text_of_rows = str(events()).lower()
    assert DAILY_WORD not in text_of_rows and not any(w in text_of_rows for w in wrong_words(DAILY_WORD, 2))


def test_a_lost_daily_word_is_recorded_and_a_practice_word_is_not(client):  # TC-004
    ann = sign_in_new_user(name="Ann")
    team = make_team(client, ann.headers)
    play(client, ann, wrong=6, win=False)
    assert [e[4] for e in of_kind("word", team)] == [{"won": False, "guesses": 6}]
    game = start(client, ann.headers, mode="practice").json()["gameId"]
    with Session(get_engine()) as s:
        answer = s.get(Game, game).word
    assert guess(client, ann.headers, game, answer).status_code == 200  # a finished practice word
    assert len(of_kind("word", team)) == 1


def test_a_crossword_solved_is_recorded_once_per_team(client):  # TC-006
    ann = sign_in_new_user(name="Ann")
    a, b = two_teams_with(client, ann)
    assert cw_put(client, ann.headers, SOLUTION).status_code == 200
    assert cw_check(client, ann.headers).json()["status"] == "solved"
    cw_check(client, ann.headers)
    for team in (a, b):
        assert [e[4] for e in of_kind("crossword", team)] == [{"result": "solved"}]


def test_only_revealing_everything_is_recorded_as_a_crossword_event(client):  # TC-007
    ann = sign_in_new_user(name="Ann")
    team = make_team(client, ann.headers)
    cell = open_cells()[0]
    assert cw_hint(client, ann.headers, mode="letter", cell=cell).status_code == 200
    assert cw_hint(client, ann.headers, mode="word", direction="across", number=PUZZLE.across[0].number).status_code == 200
    assert cw_put(client, ann.headers, BLANK).status_code in (200, 400, 409, 422)
    assert of_kind("crossword", team) == []
    assert cw_hint(client, ann.headers, mode="all").status_code == 200
    assert [e[4] for e in of_kind("crossword", team)] == [{"result": "revealed"}]


def test_creating_joining_by_code_and_accepting_an_email_invite_are_recorded(client, mailer):  # TC-008
    owner = sign_in_new_user(name="Owner")
    team = make_team(client, owner.headers)
    bea = sign_in_new_user(name="Bea")
    assert join(client, bea.headers, invite(client, owner.headers, team).json()["code"]).status_code == 200
    sam = sign_in_new_user(email="sam@example.com", name="Sam")
    assert send(client, owner.headers, team).status_code == 200
    assert accept(client, sam.headers, mailer.token()).status_code == 200
    by_user = {e[1]: e[4] for e in of_kind("joined", team)}
    assert by_user == {str(owner.user_id): {"via": "created"}, str(bea.user_id): {"via": "code"}, str(sam.user_id): {"via": "email"}}


def finish_days_before(*people, days=6):
    for person in people:
        for back in range(1, days + 1):
            add_game(person, TODAY - back)


def test_the_team_streak_reaching_seven_is_recorded_once_a_day(client):  # TC-010, TC-011
    owner = sign_in_new_user(name="Owner")
    team, (ann,) = team_of(client, owner, "Ann")
    joined_on(team, owner, TODAY - 60)
    joined_on(team, ann, TODAY - 60)
    finish_days_before(owner)  # six days in a row ending yesterday
    play(client, owner)  # today is the seventh
    assert [(e[4], e[3]) for e in of_kind("streak", team)] == [({"days": 7}, f"7:{TODAY}")]
    play(client, ann)  # a second finisher the same day adds nothing
    assert len(of_kind("streak", team)) == 1


def test_a_streak_that_is_not_a_milestone_is_quiet(client):  # TC-011
    owner = sign_in_new_user(name="Owner")
    team = make_team(client, owner.headers)
    joined_on(team, owner, TODAY - 60)
    finish_days_before(owner, days=4)  # today would be the fifth
    play(client, owner)
    assert of_kind("streak", team) == []


def test_recording_twice_leaves_one_row(client):  # TC-012
    owner = sign_in_new_user(name="Owner")
    team = make_team(client, owner.headers)
    for _ in range(2):
        with Session(get_engine()) as s:
            team_event_service.record(s, owner.user_id, "word", {"won": True, "guesses": 2}, "g1", DEFAULT_NOW)
            s.commit()
    assert len([e for e in of_kind("word", team)]) == 1


def test_a_failed_recording_never_breaks_the_game(client, monkeypatch):  # TC-013
    ann = sign_in_new_user(name="Ann")
    team = make_team(client, ann.headers)

    def down(*a, **k):
        raise SQLAlchemyError("down")

    monkeypatch.setattr(team_event_service, "insert", down)  # the insert itself fails inside record
    game = play(client, ann, wrong=1)
    assert of_kind("word", team) == []
    with Session(get_engine()) as s:
        assert s.get(Game, game).status == "won"  # the game finished and was saved


def test_leaving_or_being_removed_deletes_that_persons_events_in_that_team_only(client):  # TC-014
    owner = sign_in_new_user(name="Owner")
    team, (ann, bob) = team_of(client, owner, "Ann", "Bob")
    other_owner = sign_in_new_user(name="Other owner")
    other = make_team(client, other_owner.headers, "Other Group")
    assert join(client, ann.headers, invite(client, other_owner.headers, other).json()["code"]).status_code == 200
    play(client, ann)
    play(client, bob)
    assert client.post(f"/api/teams/{team}/leave", headers=ann.headers).status_code == 200
    assert [e[1] for e in of_kind("word", team) if e[1] == str(ann.user_id)] == []
    assert len([e for e in of_kind("word", other) if e[1] == str(ann.user_id)]) == 1
    assert client.delete(f"/api/teams/{team}/members/{bob.user_id}", headers=owner.headers).status_code == 200
    assert [e for e in of_kind("word", team) if e[1] == str(bob.user_id)] == []


# ---------------------------------------------------------------- "started" lines (activity-started TC-S1 to TC-S9)

def started(team_id=None):
    return of_kind("started", team_id)


def test_the_first_daily_guess_adds_one_started_line_per_team_without_the_word(client):  # TC-S1, TC-S2
    ann = sign_in_new_user(name="Ann")
    a, b = two_teams_with(client, ann)
    game = start(client, ann.headers).json()["gameId"]
    assert started() == []  # opening the game is not starting it (TC-S5)
    first, second = wrong_words(DAILY_WORD, 2)
    assert guess(client, ann.headers, game, first).status_code == 200
    assert guess(client, ann.headers, game, second).status_code == 200
    for team in (a, b):
        assert started(team) == [(team, str(ann.user_id), "started", game, {"game": "word"})]
    assert DAILY_WORD not in str(events()).lower()


def test_finishing_the_word_replaces_the_started_line(client):  # TC-S3
    ann = sign_in_new_user(name="Ann")
    a, b = two_teams_with(client, ann)
    game = play(client, ann, wrong=2)
    for team in (a, b):
        assert started(team) == []
        assert [e[3] for e in of_kind("word", team)] == [game]


def test_a_word_won_on_the_first_guess_never_shows_started(client):  # TC-S4
    ann = sign_in_new_user(name="Ann")
    team = make_team(client, ann.headers)
    play(client, ann, wrong=0)
    assert started(team) == []
    assert len(of_kind("word", team)) == 1


def test_a_practice_guess_adds_no_started_line(client):  # TC-S5
    ann = sign_in_new_user(name="Ann")
    team = make_team(client, ann.headers)
    game = start(client, ann.headers, mode="practice").json()["gameId"]
    with Session(get_engine()) as s:
        answer = s.get(Game, game).word
    assert guess(client, ann.headers, game, wrong_words(answer, 1)[0]).status_code == 200
    assert started(team) == []


def test_the_first_crossword_letter_adds_one_started_line(client):  # TC-S6, TC-S9
    from tests.api.test_crossword import with_letter

    ann = sign_in_new_user(name="Ann")
    team = make_team(client, ann.headers)
    assert cw_put(client, ann.headers, BLANK).status_code == 200
    assert started(team) == []  # an empty grid is not a start
    cells = open_cells()
    assert cw_put(client, ann.headers, with_letter(BLANK, cells[0], "A")).status_code == 200
    assert cw_put(client, ann.headers, with_letter(with_letter(BLANK, cells[0], "A"), cells[1], "B")).status_code == 200
    assert cw_put(client, ann.headers, BLANK).status_code == 200
    assert cw_put(client, ann.headers, with_letter(BLANK, cells[2], "C")).status_code == 200
    rows = started(team)
    assert len(rows) == 1 and rows[0][4] == {"game": "crossword"}


@pytest.mark.parametrize("body", [{"mode": "letter", "cell": 0}, {"mode": "word", "direction": "across"}])
def test_a_letter_or_word_reveal_on_an_empty_grid_is_a_start(client, body):  # TC-S7
    ann = sign_in_new_user(name="Ann")
    team = make_team(client, ann.headers)
    body = {**body, "cell": open_cells()[0]} if body["mode"] == "letter" else {**body, "number": PUZZLE.across[0].number}
    assert cw_hint(client, ann.headers, **body).status_code == 200
    assert [e[4] for e in started(team)] == [{"game": "crossword"}]


def test_losing_the_word_also_replaces_the_started_line(client):  # TC-S3
    ann = sign_in_new_user(name="Ann")
    team = make_team(client, ann.headers)
    play(client, ann, wrong=6, win=False)
    assert started(team) == [] and len(of_kind("word", team)) == 1


def test_solving_or_revealing_the_crossword_replaces_the_started_line(client):  # TC-S8
    from tests.api.test_crossword import with_letter

    ann = sign_in_new_user(name="Ann")
    bob = sign_in_new_user(name="Bob")
    team = make_team(client, ann.headers)
    assert join(client, bob.headers, invite(client, ann.headers, team).json()["code"]).status_code == 200
    assert cw_put(client, ann.headers, with_letter(BLANK, open_cells()[0], "A")).status_code == 200
    assert cw_put(client, bob.headers, with_letter(BLANK, open_cells()[0], "A")).status_code == 200
    assert len(started(team)) == 2
    assert cw_put(client, ann.headers, SOLUTION).status_code == 200
    assert cw_check(client, ann.headers).json()["status"] == "solved"
    assert [e[1] for e in started(team)] == [str(bob.user_id)]  # only Ann's line went
    assert cw_hint(client, bob.headers, mode="all").status_code == 200
    assert started(team) == []
    assert sorted(e[4]["result"] for e in of_kind("crossword", team)) == ["revealed", "solved"]


def test_a_started_kind_is_allowed_in_the_table(client):  # TC-S10 (schema)
    owner = sign_in_new_user(name="Owner")
    team_id, _ = team_of(client, owner)
    add_event(team_id, owner.user_id, kind="started", ref="g9", detail={"game": "word"})
    assert len(started(team_id)) == 1
