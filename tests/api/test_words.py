"""Learned-only dictionary entries (TC-039, TC-040)."""
import json
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text

from app.domain.words import WORDS, cluster_for_day
from tests.api.conftest import DAILY_WORD, TODAY, guess, me, other_headers, start


def get_entry(client, headers, word):
    return client.get(f"/api/words/{word}", headers=headers)


def test_a_learned_word_returns_its_entry(client, headers, daily):  # TC-039
    guess(client, headers, daily["gameId"], DAILY_WORD)
    res = get_entry(client, headers, DAILY_WORD)
    assert res.status_code == 200
    entry = next(w for w in WORDS if w.word == DAILY_WORD)
    assert res.json() == {
        "word": entry.word, "syllables": entry.syllables, "ipa": entry.ipa, "pos": entry.pos,
        "meaning": entry.meaning, "example": entry.example, "synonyms": list(entry.synonyms),
    }


def test_unlearned_unknown_and_wrongly_cased_words_are_404(client, headers, daily):  # TC-040
    guess(client, headers, daily["gameId"], DAILY_WORD)
    tomorrow = cluster_for_day(TODAY + 1).daily.word
    for word in (tomorrow, "zzzzz", DAILY_WORD.upper()):
        res = get_entry(client, headers, word)
        assert res.status_code == 404 and res.json()["error"] == "unknown-puzzle", word


def test_a_word_learned_by_someone_else_is_still_hidden(client, headers, daily):
    guess(client, headers, daily["gameId"], DAILY_WORD)
    assert get_entry(client, other_headers(), DAILY_WORD).status_code == 404


# ---------------------------------------------------------------- GET /api/learned (TC-C34 to C36, C39)

CLUSTER = cluster_for_day(TODAY)
ALL = [CLUSTER.daily.word, *(r.entry.word for r in CLUSTER.related)]
NOW = datetime(2026, 12, 2, 6, 0, tzinfo=UTC)  # Wednesday 2 December, 11:45 in Nepal


def learn(engine, player_id, word, at):
    with engine.begin() as conn:
        conn.execute(
            text("INSERT INTO learned_words (player_id, word, learned_at) VALUES (:p, :w, :t)"),
            {"p": player_id, "w": word, "t": at},
        )


def learned(client, headers, range_name):
    return client.get(f"/api/learned?range={range_name}", headers=headers)


def test_each_range_returns_its_words_newest_first(client, headers, signed_in, engine):  # TC-C34
    pid = signed_in.player_id
    # Wednesday 2 December is today; this Nepal week began on Monday 30 November, the month on Tuesday 1 December.
    plan = {
        ALL[0]: NOW,  # today
        ALL[1]: NOW - timedelta(days=1),  # Tuesday 1 December
        ALL[2]: datetime(2026, 11, 30, 6, 0, tzinfo=UTC),  # Monday 30 November: this week, but last month
        ALL[3]: datetime(2026, 11, 20, 6, 0, tzinfo=UTC),  # last month, an earlier week
    }
    for word, at in plan.items():
        learn(engine, pid, word, at)
    day = learned(client, headers, "day").json()
    week = learned(client, headers, "week").json()
    month = learned(client, headers, "month").json()
    everything = learned(client, headers, "all").json()
    assert [w["word"] for w in day["words"]] == [ALL[0]]
    assert [w["word"] for w in week["words"]] == [ALL[0], ALL[1], ALL[2]]  # Monday 30 Nov to Sunday 6 Dec
    assert [w["word"] for w in month["words"]] == [ALL[0], ALL[1]]  # December only
    assert [w["word"] for w in everything["words"]] == ALL[:4]  # newest first
    assert (day["count"], week["count"], month["count"], everything["count"]) == (1, 3, 2, 4)
    assert (day["range"], day["from"], day["to"]) == ("day", "2026-12-02", "2026-12-02")
    assert (week["from"], week["to"]) == ("2026-11-30", "2026-12-06")
    assert (month["from"], month["to"]) == ("2026-12-01", "2026-12-31")
    assert (everything["from"], everything["to"]) == (None, "2026-12-02")
    entry = day["words"][0]
    expected = next(w for w in WORDS if w.word == ALL[0])
    assert {k: entry[k] for k in ("word", "syllables", "ipa", "pos", "meaning", "example", "synonyms")} == {
        "word": expected.word, "syllables": expected.syllables, "ipa": expected.ipa, "pos": expected.pos,
        "meaning": expected.meaning, "example": expected.example, "synonyms": list(expected.synonyms),
    }
    assert entry["learnedAt"].startswith("2026-12-02T06:00:00") and set(entry["relation"]) == {
        "theme", "type", "note", "dailyWord", "learnedInCluster", "remaining",
    }
    assert day["streak"] == 0 and set(day) == {"range", "from", "to", "count", "streak", "words"}


def test_the_streak_in_the_list_is_the_live_streak(client, headers):  # TC-C34
    gid = start(client, headers).json()["gameId"]
    guess(client, headers, gid, DAILY_WORD)
    assert learned(client, headers, "day").json()["streak"] == me(client, headers).json()["stats"]["streak"] == 1


def test_the_list_needs_a_session_and_a_valid_range(client, headers):  # TC-C35
    assert client.get("/api/learned?range=day").status_code == 401  # no cookie
    for bad in ("year", "", "Day", "DAY"):
        res = client.get(f"/api/learned?range={bad}", headers=headers)
        assert res.status_code == 400 and res.json()["error"] == "bad-request", bad
    missing = client.get("/api/learned", headers=headers)  # the PRD is silent on a missing range: it is refused too
    assert missing.status_code == 400 and missing.json()["error"] == "bad-request"


def test_nobody_sees_another_players_learned_words(client, headers, signed_in, engine):  # TC-C35
    learn(engine, signed_in.player_id, ALL[0], NOW)
    assert [w["word"] for w in learned(client, headers, "all").json()["words"]] == [ALL[0]]
    assert learned(client, other_headers(), "all").json()["words"] == []


def test_only_finished_words_are_listed(client, headers):  # TC-C35, TC-C39
    started = start(client, headers).json()  # an unfinished daily game
    body = learned(client, headers, "all").json()
    assert body["words"] == [] and body["count"] == 0
    assert DAILY_WORD not in json.dumps(body)


@pytest.mark.parametrize(
    ("learned_at", "day_has_it", "week_has_it", "month_has_it"),
    [
        (datetime(2026, 12, 2, 18, 14, 59, tzinfo=UTC), True, True, True),  # 23:59:59 on Wednesday in Nepal: still today
        (datetime(2026, 12, 2, 18, 15, 1, tzinfo=UTC), False, True, True),  # 00:00:01 Thursday: the next day
    ],
)
def test_a_word_at_the_day_boundary_lands_on_the_right_side(client, headers, signed_in, engine, clock, learned_at, day_has_it, week_has_it, month_has_it):  # TC-C36
    learn(engine, signed_in.player_id, ALL[0], learned_at)
    clock.set(datetime(2026, 12, 2, 12, 0, tzinfo=UTC))
    seen = lambda r: [w["word"] for w in learned(client, headers, r).json()["words"]] == [ALL[0]]  # noqa: E731
    assert (seen("day"), seen("week"), seen("month")) == (day_has_it, week_has_it, month_has_it)


def test_the_week_starts_on_monday_and_the_month_on_the_first(client, headers, signed_in, engine, clock):  # TC-C36
    learn(engine, signed_in.player_id, ALL[0], datetime(2026, 12, 6, 17, 0, tzinfo=UTC))  # Sunday 6 Dec 22:45 in Nepal
    learn(engine, signed_in.player_id, ALL[1], datetime(2026, 11, 30, 17, 0, tzinfo=UTC))  # 22:45 on Monday 30 November in Nepal
    clock.set(datetime(2026, 12, 7, 6, 0, tzinfo=UTC))  # Monday 7 December in Nepal
    assert [w["word"] for w in learned(client, headers, "week").json()["words"]] == []  # Sunday's word belongs to last week
    assert [w["word"] for w in learned(client, headers, "month").json()["words"]] == [ALL[0]]  # 6 Dec is December, 30 Nov is not
    clock.set(datetime(2026, 12, 6, 6, 0, tzinfo=UTC))  # Sunday 6 December: the week that began on Monday 30 November
    assert {w["word"] for w in learned(client, headers, "week").json()["words"]} == {ALL[0], ALL[1]}


def test_a_related_word_from_an_earlier_day_shows_its_whole_link_even_if_the_daily_word_was_skipped(client, headers, signed_in, engine, clock):  # TC-C31
    learn(engine, signed_in.player_id, ALL[1], NOW)  # a practice word of today's cluster; the daily word is never learned
    today = learned(client, headers, "all").json()["words"][0]["relation"]
    assert today["note"] is None and today["dailyWord"] is None  # the day is not over: nothing is given away
    clock.set(NOW + timedelta(days=1))  # the next Nepal day: that cluster's daily word can no longer be played
    later = learned(client, headers, "all").json()["words"][0]["relation"]
    assert later["dailyWord"] == ALL[0] and later["note"] == CLUSTER.related[0].note
