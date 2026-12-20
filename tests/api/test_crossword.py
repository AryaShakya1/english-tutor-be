"""Today's crossword over HTTP: TC-001 to TC-023."""
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

import pytest
from sqlalchemy import text

from app.domain import crossword as cw
from tests.conftest import sign_in_new_user
from tests.services.conftest import TODAY

PUZZLE = cw.puzzle_for(TODAY)
SOLUTION = PUZZLE.solution
BLANK = cw.blank(PUZZLE)
URL = "/api/crossword/today"


def get(client, headers):
    return client.get(URL, headers=headers)


def put(client, headers, letters, puzzle_id=PUZZLE.id):
    return client.put(URL, json={"puzzleId": puzzle_id, "letters": letters}, headers=headers)


def check(client, headers, puzzle_id=PUZZLE.id):
    return client.post(f"{URL}/check", json={"puzzleId": puzzle_id}, headers=headers)


def hint(client, headers, puzzle_id=PUZZLE.id, **body):
    return client.post(f"{URL}/hint", json={"puzzleId": puzzle_id, **body}, headers=headers)


def with_letter(letters: str, cell: int, ch: str) -> str:
    return letters[:cell] + ch + letters[cell + 1 :]


def other_letter(cell: int) -> str:
    return "A" if SOLUTION[cell] != "A" else "B"


def open_cells() -> list[int]:
    return [i for i, ch in enumerate(SOLUTION) if ch != "#"]


# ---------------------------------------------------------------- reading


def test_first_open_is_a_new_puzzle_without_the_solution(client, headers):  # TC-001
    res = get(client, headers)
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "new" and body["letters"] == BLANK and body["hintsUsed"] == 0 and body["freeReveals"] == 3
    assert body["puzzleId"] == PUZZLE.id and body["layout"] == BLANK and body["solution"] is None
    assert len(body["across"]) >= 3 and len(body["down"]) >= 3
    assert all(c["length"] >= 2 and c["text"] for c in body["across"] + body["down"])
    dump = json.dumps(body)
    assert not any(row in dump for row in PUZZLE.rows if row != "#" * 5)  # no answer row is in the body
    assert res.headers["cache-control"] == "no-store"
    assert res.headers["content-type"].startswith("application/json")


def test_opening_the_page_creates_nothing(client, headers, engine):
    get(client, headers)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM crossword_runs")).scalar() == 0


@pytest.mark.parametrize("method,path", [("get", ""), ("put", ""), ("post", "/check"), ("post", "/hint")])
def test_every_route_needs_a_signed_in_user(client, method, path):  # TC-002
    res = getattr(client, method)(URL + path, **({} if method == "get" else {"json": {}}))
    assert res.status_code == 401 and res.json()["error"] == "unauthorized"


def test_two_players_get_the_same_puzzle_with_their_own_letters(client, headers):  # TC-005
    mine = sign_in_new_user().headers
    put(client, headers, with_letter(BLANK, open_cells()[0], SOLUTION[open_cells()[0]]))
    a, b = get(client, headers).json(), get(client, mine).json()
    assert a["puzzleId"] == b["puzzleId"] and a["layout"] == b["layout"]
    assert a["letters"] != b["letters"] and b["letters"] == BLANK


def test_the_puzzle_changes_at_nepal_midnight(client, headers, clock):  # TC-006
    clock.set(datetime(2026, 12, 2, 18, 14, tzinfo=UTC))  # 23:59 in Nepal, still today
    before = get(client, headers).json()
    put(client, headers, with_letter(BLANK, open_cells()[0], SOLUTION[open_cells()[0]]))
    clock.set(datetime(2026, 12, 2, 18, 15, tzinfo=UTC))  # 00:00 in Nepal, tomorrow
    after = get(client, headers).json()
    assert after["puzzleId"] != before["puzzleId"]
    assert after["status"] == "new" and after["letters"] == cw.blank(cw.puzzle_for(TODAY + 1))


# ---------------------------------------------------------------- saving


def test_saved_letters_come_back_and_the_run_is_in_progress(client, headers):  # TC-007
    cell = open_cells()[0]
    letters = with_letter(BLANK, cell, SOLUTION[cell])
    assert put(client, headers, letters).status_code == 200
    body = get(client, headers).json()
    assert body["letters"] == letters and body["status"] == "in_progress"


def test_lower_case_letters_are_saved_in_upper_case(client, headers):
    cell = open_cells()[0]
    res = put(client, headers, with_letter(BLANK, cell, SOLUTION[cell].lower()))
    assert res.status_code == 200 and res.json()["letters"][cell] == SOLUTION[cell]


def test_bad_letters_are_refused_and_nothing_is_saved(client, headers):  # TC-008
    good = with_letter(BLANK, open_cells()[0], SOLUTION[open_cells()[0]])
    put(client, headers, good)
    block = SOLUTION.index("#")
    for bad in (BLANK[:-1], BLANK + ".", with_letter(BLANK, open_cells()[1], "1"), with_letter(BLANK, block, "A"), None, 7):
        res = put(client, headers, bad)
        assert res.status_code == 400 and res.json()["error"] == "bad-request", bad
    assert client.put(URL, content="not json", headers={**headers, "content-type": "application/json"}).status_code == 400
    assert get(client, headers).json()["letters"] == good


def test_a_finished_puzzle_cannot_be_changed(client, headers):  # TC-009
    put(client, headers, SOLUTION)
    assert check(client, headers).json()["status"] == "solved"
    assert put(client, headers, BLANK).status_code == 400
    assert get(client, headers).json()["letters"] == SOLUTION
    other = sign_in_new_user().headers
    assert hint(client, other, mode="all").json()["status"] == "revealed"
    assert put(client, other, BLANK).status_code == 400


def test_two_first_requests_make_one_run(client, headers, engine):  # TC-010
    cell = open_cells()[0]
    letters = with_letter(BLANK, cell, SOLUTION[cell])
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda _: put(client, headers, letters), range(2)))
    assert [r.status_code for r in results] == [200, 200]
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM crossword_runs")).scalar() == 1


# ---------------------------------------------------------------- checking


def test_check_returns_wrong_cells_and_costs_nothing(client, headers):  # TC-012
    cells = open_cells()
    letters = with_letter(with_letter(BLANK, cells[0], other_letter(cells[0])), cells[1], other_letter(cells[1]))
    letters = with_letter(letters, cells[2], SOLUTION[cells[2]])
    put(client, headers, letters)
    body = check(client, headers).json()
    assert body["wrong"] == [cells[0], cells[1]] and body["status"] == "in_progress" and body["hintsUsed"] == 0
    assert body["letters"][cells[0]] == other_letter(cells[0])  # the wrong letter is left as typed
    assert body["solution"] is None


def test_a_complete_correct_grid_is_solved_and_stays_solved(client, headers):  # TC-013
    put(client, headers, SOLUTION)
    body = check(client, headers).json()
    assert body["status"] == "solved" and body["wrong"] == [] and body["solution"] == SOLUTION
    assert check(client, headers).json()["status"] == "solved"


def test_a_partly_filled_correct_grid_is_not_solved(client, headers):
    cells = open_cells()
    put(client, headers, with_letter(SOLUTION, cells[-1], "."))
    body = check(client, headers).json()
    assert body["status"] == "in_progress" and body["wrong"] == []


# ---------------------------------------------------------------- hints


def test_reveal_letter_fills_one_cell(client, headers):  # TC-014
    cell = open_cells()[3]
    body = hint(client, headers, mode="letter", cell=cell).json()
    assert body["letters"][cell] == SOLUTION[cell] and body["revealed"] == [cell]
    assert body["hintsUsed"] == 1 and body["freeReveals"] == 2 and body["status"] == "in_progress"


def test_reveal_word_fills_the_word_for_one_reveal(client, headers):  # TC-015
    clue = PUZZLE.across[0]
    cells = cw.word_cells(PUZZLE, "across", clue.number)
    body = hint(client, headers, mode="word", direction="across", number=clue.number).json()
    assert body["revealed"] == cells and all(body["letters"][i] == SOLUTION[i] for i in cells)
    assert body["hintsUsed"] == 1


def test_the_fourth_letter_or_word_reveal_is_refused_but_reveal_all_works(client, headers):  # TC-016
    cells = open_cells()
    for cell in cells[:3]:
        assert hint(client, headers, mode="letter", cell=cell).status_code == 200
    for body in ({"mode": "letter", "cell": cells[5]}, {"mode": "word", "direction": "down", "number": PUZZLE.down[0].number}):
        res = hint(client, headers, **body)
        assert res.status_code == 400 and res.json()["error"] == "bad-request"
    state = get(client, headers).json()
    assert state["hintsUsed"] == 3 and state["freeReveals"] == 0 and state["letters"][cells[5]] == "."
    assert hint(client, headers, mode="all").status_code == 200


def test_reveal_all_ends_the_puzzle(client, headers):  # TC-017
    body = hint(client, headers, mode="all").json()
    assert body["status"] == "revealed" and body["solution"] == SOLUTION and body["letters"] == SOLUTION
    assert put(client, headers, BLANK).status_code == 400
    assert check(client, headers).json()["status"] == "revealed"


def test_invalid_hint_requests_are_refused_and_cost_nothing(client, headers):  # TC-018
    block = SOLUTION.index("#")
    bad = [
        {"mode": "peek"}, {"mode": None}, {}, {"mode": "letter"}, {"mode": "letter", "cell": -1}, {"mode": "letter", "cell": 25},
        {"mode": "letter", "cell": block}, {"mode": "letter", "cell": "3"}, {"mode": "word", "direction": "across", "number": 99},
        {"mode": "word", "direction": "sideways", "number": 1}, {"mode": "word", "direction": "across"},
    ]
    for body in bad:
        res = client.post(f"{URL}/hint", json={"puzzleId": PUZZLE.id, **body}, headers=headers)
        assert res.status_code == 400 and res.json()["error"] == "bad-request", body
    assert get(client, headers).json()["hintsUsed"] == 0


def test_a_reveal_that_adds_nothing_is_free(client, headers):
    cell = open_cells()[0]
    put(client, headers, with_letter(BLANK, cell, SOLUTION[cell]))
    body = hint(client, headers, mode="letter", cell=cell).json()
    assert body["revealed"] == [] and body["hintsUsed"] == 0


def test_a_reveal_that_completes_a_correct_grid_is_solved_by_check(client, headers):  # TC-019
    cells = open_cells()
    put(client, headers, with_letter(SOLUTION, cells[-1], other_letter(cells[-1])))
    assert check(client, headers).json()["wrong"] == [cells[-1]]
    hint(client, headers, mode="letter", cell=cells[-1])
    body = check(client, headers).json()
    assert body["status"] == "solved" and body["hintsUsed"] == 1


# ---------------------------------------------------------------- devices, players, a new day


def test_progress_follows_the_player_to_another_device(client, headers, make_client):  # TC-020
    cell = open_cells()[0]
    letters = with_letter(BLANK, cell, SOLUTION[cell])
    put(client, headers, letters)
    hint(client, headers, mode="letter", cell=open_cells()[1])
    second = make_client()
    body = get(second, headers).json()
    assert body["hintsUsed"] == 1 and body["letters"][cell] == SOLUTION[cell]


def test_players_do_not_see_or_change_each_other(client, headers):  # TC-021
    mine = sign_in_new_user().headers
    put(client, headers, SOLUTION)
    check(client, headers)
    other = get(client, mine).json()
    assert other["status"] == "new" and other["letters"] == BLANK
    assert put(client, mine, BLANK).status_code == 200
    assert get(client, headers).json()["status"] == "solved"


def test_saving_the_wrong_days_puzzle_is_refused(client, headers):  # TC-022
    cell = open_cells()[0]
    letters = with_letter(BLANK, cell, SOLUTION[cell])
    put(client, headers, letters)
    yesterday = cw.puzzle_for(TODAY - 1).id
    for res in (put(client, headers, BLANK, puzzle_id=yesterday), check(client, headers, yesterday), hint(client, headers, yesterday, mode="all")):
        assert res.status_code == 409 and res.json()["error"] == "puzzle-changed" and "new puzzle" in res.json()["message"]
    assert put(client, headers, BLANK, puzzle_id=None).status_code == 400
    assert get(client, headers).json()["letters"] == letters


def test_errors_use_the_shared_shape(client, headers):  # TC-023
    res = put(client, headers, "short")
    assert set(res.json()) == {"error", "message"} and res.json()["message"]
