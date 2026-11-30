"""Games over HTTP (TC-007, 008, 017-023, 026-029, 036 and the HTTP side of the rest)."""
from datetime import timedelta

from sqlalchemy import text

from app.domain.rules import daily_index
from app.domain.words import WORDS
from tests.api.conftest import DAILY_WORD, TODAY, guess, hint, me, other_headers, start, wrong_words


def test_daily_game_is_created_once(client, headers, engine):  # TC-007
    a, b = start(client, headers).json(), start(client, headers).json()
    assert a["gameId"] == b["gameId"] and a["clue"] == b["clue"]
    assert a["mode"] == "daily" and a["day"] == TODAY and a["rows"] == [] and a["done"] is False
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM games")).scalar() == 1


def test_the_answer_never_appears_in_a_response_while_playing(client, headers):  # TC-008
    first = start(client, headers)
    gid = first.json()["gameId"]
    bodies = [first, guess(client, headers, gid, wrong_words(DAILY_WORD, 1)[0]), hint(client, headers, gid), me(client, headers)]
    for res in bodies:
        assert DAILY_WORD not in res.text, res.url
    assert bodies[1].json()["entry"] is None and bodies[1].json()["result"] is None


def test_game_view_shape(client, headers, daily):
    assert set(daily) == {"gameId", "mode", "day", "clue", "rows", "hint", "bought", "canBuyHint", "done", "won", "entry"}
    assert set(daily["clue"]) == {"pos", "meaning"}
    assert daily["hint"] == [None] * 5 and daily["bought"] == [] and daily["canBuyHint"] is True


def test_not_a_word_is_422_and_costs_no_try(client, headers, daily):  # TC-017
    res = guess(client, headers, daily["gameId"], "zzzzz")
    assert res.status_code == 422
    assert res.json() == {"error": "not-a-word", "message": '"zzzzz" is not in the word list.'}
    assert start(client, headers).json()["rows"] == []


def test_badly_formed_guesses_are_400(client, headers, daily):  # TC-018
    gid = daily["gameId"]
    for body in ({"guess": "abc"}, {"guess": 12345}, {}):
        res = client.post(f"/api/games/{gid}/guesses", json=body, headers=headers)
        assert res.status_code == 400 and res.json()["error"] == "bad-request", body
    res = client.post(f"/api/games/{gid}/guesses", content="not json", headers={**headers, "Content-Type": "application/json"})
    assert res.status_code == 400 and res.json()["error"] == "bad-request"
    assert start(client, headers).json()["rows"] == []


def test_a_wrong_guess_returns_marks_and_the_game_goes_on(client, headers, daily):
    word = wrong_words(DAILY_WORD, 1)[0]
    res = guess(client, headers, daily["gameId"], word)
    body = res.json()
    assert res.status_code == 200 and body["rows"][0]["guess"] == word
    assert all(m in ("hit", "near", "miss") for m in body["rows"][0]["marks"])
    assert body["done"] is False and body["result"] is None and body["entry"] is None


def test_seventh_guess_and_guess_after_a_win_are_refused(client, headers):  # TC-019
    lost = start(client, headers, "practice").json()
    # the practice answer is found from the clue (the test knows the word list)
    answer = next(w.word for w in WORDS if w.meaning == lost["clue"]["meaning"])
    for g in wrong_words(answer, 6):
        res = guess(client, headers, lost["gameId"], g)
    assert res.json()["done"] is True and res.json()["won"] is False
    over = guess(client, headers, lost["gameId"], wrong_words(answer, 1)[0])
    assert over.status_code == 400 and over.json()["error"] == "bad-request"

    daily = start(client, headers).json()
    assert guess(client, headers, daily["gameId"], DAILY_WORD).json()["won"] is True
    again = guess(client, headers, daily["gameId"], wrong_words(DAILY_WORD, 1)[0])
    assert again.status_code == 400 and again.json()["message"] == "The game was already won."


def test_everyone_gets_the_same_daily_word_and_it_changes_at_nepal_midnight(client, clock):  # TC-036
    a, b = start(client, other_headers()).json(), start(client, other_headers()).json()
    assert a["clue"] == b["clue"]
    assert a["clue"]["meaning"] == WORDS[daily_index(TODAY, len(WORDS))].meaning
    h = other_headers()
    clock.set(clock.now().replace(hour=18, minute=14, second=59))  # 23:59:59 Nepal
    assert start(client, h).json()["day"] == TODAY
    clock.set(clock.now() + timedelta(seconds=1))  # 00:00:00 Nepal
    nxt = start(client, h).json()
    assert nxt["day"] == TODAY + 1 and nxt["clue"]["meaning"] == WORDS[daily_index(TODAY + 1, len(WORDS))].meaning


# --- finishing (HTTP side of TC-020..023)
def test_a_daily_win_returns_the_entry_and_the_reward(client, headers, daily):  # TC-020 / 023
    guess(client, headers, daily["gameId"], wrong_words(DAILY_WORD, 1)[0])
    res = guess(client, headers, daily["gameId"], DAILY_WORD)
    body = res.json()
    assert body["done"] and body["won"] and body["entry"]["word"] == DAILY_WORD
    assert set(body["entry"]) == {"word", "syllables", "ipa", "pos", "meaning", "example", "synonyms"}
    r = body["result"]
    assert r["gained"] == 60 + 20 * 4 + 10 * 1 and r["hintCost"] == 0 and r["levelUp"] is False
    assert r["stats"]["streak"] == 1 and r["stats"]["played"] == 1 and r["stats"]["learned"] == [DAILY_WORD]
    assert [b["id"] for b in r["unlocked"]] == ["first-word", "no-hints", "sharp-eye"]
    assert r["level"]["level"] == 1 and r["stats"]["xp"] == r["gained"]
    # reopening shows the finished game, with no second reward
    again = start(client, headers).json()
    assert again["done"] and again["entry"]["word"] == DAILY_WORD
    m = me(client, headers).json()
    assert m["stats"]["xp"] == r["gained"] and m["introSeen"] is True and m["stats"]["learned"] == [DAILY_WORD]


def test_a_practice_win_leaves_the_streak_alone(client, headers):  # TC-021
    p = start(client, headers, "practice").json()
    word = next(w.word for w in WORDS if w.meaning == p["clue"]["meaning"])
    r = guess(client, headers, p["gameId"], word).json()["result"]
    assert r["gained"] == 80 and r["stats"]["streak"] == 0 and r["stats"]["played"] == 0


def test_a_loss_after_six_wrong_guesses(client, headers, daily):  # TC-022
    for g in wrong_words(DAILY_WORD, 6):
        res = guess(client, headers, daily["gameId"], g)
    body = res.json()
    assert body["done"] and not body["won"] and body["entry"]["word"] == DAILY_WORD
    assert body["result"]["gained"] == 10 and body["result"]["stats"]["streak"] == 0


# --- hints (HTTP side of TC-026..029)
def test_hints_reveal_letters_up_to_two_and_cost_xp(client, headers, daily):  # TC-026 / 027 / 029
    gid = daily["gameId"]
    one = hint(client, headers, gid).json()
    assert len(one["bought"]) == 1 and one["canBuyHint"] is True
    two = hint(client, headers, gid).json()
    assert len(two["bought"]) == 2 and two["canBuyHint"] is False
    assert hint(client, headers, gid).json() == two  # a third changes nothing
    assert [c for c in two["hint"] if c] and all(DAILY_WORD[i] == two["hint"][i] for i in two["bought"])
    res = guess(client, headers, gid, DAILY_WORD).json()
    assert res["result"]["hintCost"] == 60 and res["result"]["gained"] == 60 + 100 + 10 - 60
    assert "no-hints" not in [b["id"] for b in res["result"]["unlocked"]]


def test_a_hint_on_a_finished_game_changes_nothing(client, headers, daily):  # TC-028
    guess(client, headers, daily["gameId"], DAILY_WORD)
    out = hint(client, headers, daily["gameId"]).json()
    assert out["bought"] == [] and out["done"] and out["canBuyHint"] is False


def test_free_first_letter_after_three_wrong_guesses(client, headers, daily):
    for g in wrong_words(DAILY_WORD, 3):
        res = guess(client, headers, daily["gameId"], g)
    assert res.json()["hint"][0] == DAILY_WORD[0]


# --- practice, modes, rollover
def test_practice_resumes_and_never_gives_todays_word(client, headers):
    a = start(client, headers, "practice").json()
    assert start(client, headers, "practice").json()["gameId"] == a["gameId"]
    assert a["day"] is None and a["clue"]["meaning"] != WORDS[daily_index(TODAY, len(WORDS))].meaning


def test_unknown_mode_is_a_bad_request(client, headers):
    res = start(client, headers, "weekly")
    assert res.status_code == 400 and res.json()["error"] == "bad-request"
    assert client.post("/api/games", json={}, headers=headers).status_code == 400


def test_remember_false_keeps_the_players_last_choice(client, headers):
    start(client, headers, "practice")
    start(client, headers, "daily", remember=False)
    assert me(client, headers).json()["lastMode"] == "practice"
    start(client, headers, "daily")
    assert me(client, headers).json()["lastMode"] == "daily"


def test_an_unfinished_daily_is_abandoned_at_the_next_nepal_day(client, headers, daily, clock):  # TC-037 / 038
    guess(client, headers, daily["gameId"], wrong_words(DAILY_WORD, 1)[0])
    clock.set(clock.now() + timedelta(days=1))
    res = start(client, headers).json()
    assert res["gameId"] != daily["gameId"] and res["day"] == TODAY + 1 and res["rows"] == []
    old = guess(client, headers, daily["gameId"], DAILY_WORD)
    assert old.status_code == 404 and old.json()["error"] == "unknown-puzzle"
    assert me(client, headers).json()["stats"]["learned"] == []
