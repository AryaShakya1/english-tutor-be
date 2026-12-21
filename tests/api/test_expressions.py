"""Today's expression over HTTP: TC-4."""
from datetime import UTC, datetime

from app.domain import expressions as ex

URL = "/api/expressions/today"
KEYS = {"day", "date", "number", "kind", "phrase", "moment", "plain", "upgraded", "meaning", "origin"}


def test_signed_in_gets_one_expression_in_camel_case_and_no_earlier_days_on_day_one(client, headers, clock):  # TC-4
    clock.set(datetime(2026, 12, 21, 6, 0, tzinfo=UTC))
    res = client.get(URL, headers=headers)
    assert res.status_code == 200 and res.headers["cache-control"] == "no-store"
    body = res.json()
    assert set(body) == {"today", "recent"} and set(body["today"]) == KEYS
    assert (body["today"]["kind"], body["today"]["number"], body["today"]["phrase"]) == ("idiom", 1, "Break a leg")
    assert body["recent"] == []


def test_the_expression_changes_at_nepal_midnight_and_the_day_before_is_listed(client, headers, clock):  # TC-1, TC-4
    clock.set(datetime(2026, 12, 21, 18, 30, tzinfo=UTC))  # Nepal 00:15 on 22 December
    body = client.get(URL, headers=headers).json()
    assert (body["today"]["kind"], body["today"]["number"]) == ("metaphor", 2)
    assert [e["number"] for e in body["recent"]] == [1] and body["recent"][0]["phrase"] == ex.for_day(ex.START_DAY).phrase


def test_signed_out_is_refused(client):  # TC-4
    res = client.get(URL)
    assert res.status_code == 401 and res.json()["error"] == "unauthorized"
