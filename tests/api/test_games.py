"""Games over HTTP (TC-007, 008, 017-023, 026-029, 036 and the HTTP side of the rest)."""
from datetime import timedelta

from sqlalchemy import text

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

from app.domain.words import CLUSTERS, WORDS, cluster_for_day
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
    assert a["clue"]["meaning"] == cluster_for_day(TODAY).daily.meaning
    h = other_headers()
    clock.set(clock.now().replace(hour=18, minute=14, second=59))  # 23:59:59 Nepal
    assert start(client, h).json()["day"] == TODAY
    clock.set(clock.now() + timedelta(seconds=1))  # 00:00:00 Nepal
    nxt = start(client, h).json()
    assert nxt["day"] == TODAY + 1 and nxt["clue"]["meaning"] == cluster_for_day(TODAY + 1).daily.meaning


# --- finishing (HTTP side of TC-020..023)
def test_a_daily_win_returns_the_entry_and_the_reward(client, headers, daily):  # TC-020 / 023
    guess(client, headers, daily["gameId"], wrong_words(DAILY_WORD, 1)[0])
    res = guess(client, headers, daily["gameId"], DAILY_WORD)
    body = res.json()
    assert body["done"] and body["won"] and body["entry"]["word"] == DAILY_WORD
    assert set(body["entry"]) == {"word", "syllables", "ipa", "pos", "meaning", "example", "synonyms", "relation"}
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


def test_a_practice_win_counts_for_the_streak_but_not_for_played(client, headers):  # TC-021, TC-C27
    p = start(client, headers, "practice").json()
    word = next(w.word for w in WORDS if w.meaning == p["clue"]["meaning"])
    r = guess(client, headers, p["gameId"], word).json()["result"]
    assert r["gained"] == 80 and r["stats"]["streak"] == 1 and r["stats"]["played"] == 0


def test_a_loss_after_six_wrong_guesses(client, headers, daily):  # TC-022
    for g in wrong_words(DAILY_WORD, 6):
        res = guess(client, headers, daily["gameId"], g)
    body = res.json()
    assert body["done"] and not body["won"] and body["entry"]["word"] == DAILY_WORD
    assert body["result"]["gained"] == 10 and body["result"]["stats"]["streak"] == 1  # a loss still starts the streak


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
    assert a["day"] is None and a["clue"]["meaning"] != cluster_for_day(TODAY).daily.meaning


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


# ---------------------------------------------------------------- clusters, limit, streak, relation (TC-C13 to C39)

CLUSTER = cluster_for_day(TODAY)
RELATED = [r.entry.word for r in CLUSTER.related]


def finish(client, headers, mode="daily", answer=None, win=True):
    """Starts a game and finishes it (a win, or six wrong guesses). Returns the last answer."""
    game = start(client, headers, mode)
    assert game.status_code == 200, game.text
    gid = game.json()["gameId"]
    word = answer or next(w.word for w in WORDS if w.meaning == game.json()["clue"]["meaning"])
    if win:
        return guess(client, headers, gid, word)
    for g in wrong_words(word, 6):
        res = guess(client, headers, gid, g)
    return res


def test_two_players_get_the_same_daily_word_and_the_same_practice_order(client):  # TC-C13
    a, b = other_headers(), other_headers()
    assert start(client, a).json()["clue"] == start(client, b).json()["clue"]
    first = [start(client, h, "practice").json()["clue"]["meaning"] for h in (a, b)]
    assert first[0] == first[1] == CLUSTER.related[0].entry.meaning


def test_no_cluster_for_today_is_409_not_scheduled_for_both_modes_and_creates_nothing(client, headers, clock, engine):  # TC-C15
    for moment in (datetime(2026, 11, 1, 6, 0, tzinfo=UTC), clock.now() + timedelta(days=len(CLUSTERS))):
        clock.set(moment)
        for mode in ("daily", "practice"):
            res = start(client, headers, mode)
            assert res.status_code == 409 and res.json()["error"] == "not-scheduled" and res.json()["message"] == "New words are coming."
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM games")).scalar() == 0


def test_the_sixth_start_is_409_daily_limit_and_creates_nothing(client, headers, engine):  # TC-C19
    for mode in ["daily", "practice", "practice", "practice", "practice"]:
        assert finish(client, headers, mode).json()["won"] is True
    res = start(client, headers, "practice")
    assert res.status_code == 409
    assert res.json() == {"error": "daily-limit", "message": "You've played your 5 words today."}
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM games")).scalar() == 5


def test_resuming_at_the_limit_works_from_another_device(client, make_client, headers):  # TC-C20
    for mode in ["daily", "practice", "practice", "practice"]:
        finish(client, headers, mode)
    fifth = start(client, headers, "practice").json()  # the fifth game, unfinished
    other_device = make_client()
    for device in (client, other_device):
        again = start(device, headers, "practice")
        assert again.status_code == 200 and again.json()["gameId"] == fifth["gameId"]


def test_simultaneous_starts_at_four_games_never_make_a_sixth(client, make_client, headers, signed_in, engine):  # TC-C21
    others = [w.word for w in WORDS if w.word not in (CLUSTER.daily.word, *RELATED)][:4]
    with engine.begin() as conn:
        for w in others:
            conn.execute(
                text("INSERT INTO games (id, player_id, mode, day, word, status, started_day) VALUES (gen_random_uuid(), :p, 'practice', NULL, :w, 'lost', :d)"),
                {"p": signed_in.player_id, "w": w, "d": TODAY},
            )
    clients = [make_client(), make_client()]
    barrier = threading.Barrier(2)

    def go(i):
        barrier.wait()
        return start(clients[i], headers, ["daily", "practice"][i]).status_code

    with ThreadPoolExecutor(2) as pool:
        statuses = sorted(pool.map(go, range(2)))
    assert statuses == [200, 409]  # one more game, and one refusal: never a sixth, never a 500
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM games")).scalar() == 5


def test_me_and_the_finish_result_carry_the_daily_limit(client, headers):  # TC-C22
    assert me(client, headers).json()["dailyLimit"] == {"max": 5, "used": 0, "resetsAt": "2026-12-02T18:15:00Z", "wordsLeftToday": 5}
    body = finish(client, headers, "daily").json()
    assert body["result"]["dailyLimit"] == {"max": 5, "used": 1, "resetsAt": "2026-12-02T18:15:00Z", "wordsLeftToday": 4}
    assert me(client, headers).json()["dailyLimit"]["wordsLeftToday"] == 4


def test_a_game_started_before_nepal_midnight_counts_for_that_day(client, headers, clock):  # TC-C22, TC-C23
    clock.set(datetime(2026, 12, 2, 18, 5, tzinfo=UTC))  # 23:50 in Nepal
    assert start(client, headers).status_code == 200
    assert me(client, headers).json()["dailyLimit"]["used"] == 1
    clock.set(datetime(2026, 12, 2, 18, 16, tzinfo=UTC))  # 00:01 the next day in Nepal
    assert me(client, headers).json()["dailyLimit"]["used"] == 0
    assert start(client, headers, "practice").status_code == 200  # a fresh day: the carried-over word is not in the way


def test_the_streak_grows_with_any_finished_word_and_a_loss_does_not_reset_it(client, headers, clock):  # TC-C29
    day = lambda i: cluster_for_day(TODAY + i).daily.word  # noqa: E731
    assert finish(client, headers, answer=day(0)).json()["result"]["stats"]["streak"] == 1
    clock.set(clock.now() + timedelta(days=1))
    assert finish(client, headers, answer=day(1)).json()["result"]["stats"]["streak"] == 2
    clock.set(clock.now() + timedelta(days=1))
    lost = finish(client, headers, answer=day(2), win=False).json()  # day 3 is a loss
    assert lost["won"] is False and lost["result"]["stats"]["streak"] == 3 and lost["result"]["stats"]["best"] == 3
    assert me(client, headers).json()["stats"]["streak"] == 3
    clock.set(clock.now() + timedelta(days=2))  # day 4 is skipped; it is now day 5
    assert me(client, headers).json()["stats"]["streak"] == 0  # the live streak is gone, the best is kept
    assert me(client, headers).json()["stats"]["best"] == 3
    assert finish(client, headers, answer=day(4)).json()["result"]["stats"]["streak"] == 1


def test_the_relation_hides_the_daily_word_until_it_is_learned(client, headers):  # TC-C32
    practice = finish(client, headers, "practice").json()
    rel = practice["entry"]["relation"]
    assert rel["theme"] == CLUSTER.theme and rel["type"] == CLUSTER.related[0].relation
    assert rel["note"] is None and rel["dailyWord"] is None
    assert CLUSTER.daily.word not in json.dumps(practice["entry"]["relation"])  # the answer is nowhere in it
    daily = finish(client, headers, "daily").json()["entry"]["relation"]
    assert daily["dailyWord"] == CLUSTER.daily.word and daily["type"] is None
    assert daily["learnedInCluster"] == [RELATED[0]] and daily["remaining"] == 3
    again = finish(client, headers, "practice").json()["entry"]["relation"]
    assert again["dailyWord"] == CLUSTER.daily.word and again["note"] == CLUSTER.related[1].note


def test_the_unfinished_word_is_in_no_response(client, headers):  # TC-C39
    first = start(client, headers)
    gid = first.json()["gameId"]
    responses = [first, guess(client, headers, gid, wrong_words(DAILY_WORD, 1)[0]), hint(client, headers, gid), me(client, headers)]
    responses.append(client.get("/api/learned?range=all", headers=headers))
    for res in responses:
        assert DAILY_WORD not in res.text, res.url

