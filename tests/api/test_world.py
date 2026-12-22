"""The world explorer over HTTP."""
from app.domain import world as w
from tests.conftest import sign_in_new_user

URL = "/api/world"


def get(client, who):
    res = client.get(URL, headers=who.headers)
    assert res.status_code == 200, res.text
    return res.json()


def begin(client, who, mode="flags", region="World"):
    return client.post(f"{URL}/round", json={"mode": mode, "region": region}, headers=who.headers)


def send(client, who, rnd, answer, step=None):
    return client.post(f"{URL}/round/answer", json={"id": rnd["id"], "step": rnd["step"] if step is None else step, "answer": answer}, headers=who.headers)


def known(client, who):
    return {c["code"]: c["known"] for c in get(client, who)["countries"] if c["known"]}


def test_a_new_player_sees_the_whole_world(client, signed_in):
    body = get(client, signed_in)
    assert len(body["countries"]) == 195 and body["round"] is None and body["regions"][0] == "World"
    assert known(client, signed_in) == {}


def test_a_full_round_marks_what_was_right_and_what_was_not(client, signed_in):
    rnd = begin(client, signed_in, "tour", "Asia").json()
    codes = []
    while rnd["question"]:
        q = rnd["question"]
        right = rnd["step"] != 0
        body = send(client, signed_in, rnd, q["code"] if right else None).json()
        assert body["feedback"]["correct"] is right and body["feedback"]["code"] == q["code"]
        assert body["feedback"]["known"] == ([q["kind"]] if right else [])
        codes += [q["code"]] if right else []
        rnd = body["round"]
    assert (rnd["step"], [r["correct"] for r in rnd["results"]]) == (10, [False] + [True] * 9)
    assert set(known(client, signed_in)) == set(codes)
    assert get(client, signed_in)["round"] is None


def test_a_wrong_answer_forgets_the_country(client, signed_in):
    everything = {c.code for c in w.COUNTRIES}
    while not (have := known(client, signed_in)):
        rnd = begin(client, signed_in).json()
        send(client, signed_in, rnd, rnd["question"]["code"])
    code = next(iter(have))
    for _ in range(80):  # rounds bring known countries back; answer wrongly until this one has come
        rnd = begin(client, signed_in).json()
        while rnd["question"]:
            asked = rnd["question"]["code"]
            rnd = send(client, signed_in, rnd, min(everything - {asked})).json()["round"]
        if code not in known(client, signed_in):
            return
    raise AssertionError("it never came back")


def test_a_reload_carries_on_and_a_retry_changes_nothing(client, signed_in):
    rnd = begin(client, signed_in).json()
    first = send(client, signed_in, rnd, rnd["question"]["code"]).json()
    assert send(client, signed_in, rnd, None).json() == first
    assert get(client, signed_in)["round"] == first["round"]


def test_what_is_refused(client, signed_in):
    assert begin(client, signed_in, "nope").status_code == 400
    assert begin(client, signed_in, "flags", "Moon").status_code == 400
    old = begin(client, signed_in).json()
    rnd = begin(client, signed_in).json()
    gone = send(client, signed_in, old, "NP")
    assert gone.status_code == 409 and gone.json()["error"] == "puzzle-changed"
    for step in (-1, 1, "0", True):
        assert send(client, signed_in, rnd, "NP", step).status_code == 400
    assert send(client, signed_in, rnd, "ZZ").status_code == 400
    assert send(client, signed_in, rnd, ["NP"]).status_code == 400


def test_it_is_private_and_needs_a_session(client, signed_in):
    rnd = begin(client, signed_in).json()
    send(client, signed_in, rnd, rnd["question"]["code"])
    other = sign_in_new_user()
    assert known(client, other) == {} and send(client, other, rnd, "NP").status_code == 409
    assert client.get(URL).status_code == 401
    assert client.post(f"{URL}/round", json={"mode": "flags", "region": "World"}).status_code == 401
