from http.cookies import SimpleCookie

import pytest

from tests.conftest import sign_in_new_user
from tests.services.conftest import DAILY_WORD, TODAY, wrong_words  # noqa: F401  (shared constants and helper)


def start(client, headers, mode="daily", **extra):
    return client.post("/api/games", json={"mode": mode, **extra}, headers=headers)


def guess(client, headers, game_id, word):
    return client.post(f"/api/games/{game_id}/guesses", json={"guess": word}, headers=headers)


def hint(client, headers, game_id):
    return client.post(f"/api/games/{game_id}/hints", headers=headers)


def me(client, headers):
    return client.get("/api/me", headers=headers)


def other_headers() -> dict[str, str]:
    """The session cookie of another, brand new signed-in user."""
    return sign_in_new_user().headers


@pytest.fixture
def daily(client, headers):
    """Today's daily game, started."""
    res = start(client, headers)
    assert res.status_code == 200
    return res.json()


# ---------------------------------------------------------------- accounts

PASSWORD = "correct horse"


def post(client, path: str, body=None, *, ip: str | None = None, headers: dict | None = None, **kwargs):
    """POST JSON. `ip` is sent as X-Forwarded-For, which counts only when the test turned trusted_proxy_hops on."""
    h = dict(headers or {})
    if ip:
        h["X-Forwarded-For"] = ip
    return client.post(path, json=body, headers=h, **kwargs)


def signup(client, email="asha@example.com", password=PASSWORD, name="Asha", accepted_terms=True, **kw):
    body = {"email": email, "password": password}
    if accepted_terms is not None:
        body["acceptedTerms"] = accepted_terms
    if name is not None:
        body["name"] = name
    return post(client, "/api/auth/signup", body, **kw)


def register(client, email="asha@example.com", password=PASSWORD, name="Asha", **kw):
    """Sign up and open the emailed link, like a person would: the response is the signed-in one (cookies in the jar)."""
    res = signup(client, email=email, password=password, name=name, **kw)
    assert res.status_code == 200, res.text
    return verify(client, client.mailer.token(email.strip().lower()), **kw)


def verify(client, token, **kw):
    return post(client, "/api/auth/verify-email", {"token": token}, **kw)


def resend(client, email="asha@example.com", **kw):
    return post(client, "/api/auth/resend-verification", {"email": email}, **kw)


def login(client, email="asha@example.com", password=PASSWORD, **kw):
    return post(client, "/api/auth/login", {"email": email, "password": password}, **kw)


def refresh(client, **kw):
    return post(client, "/api/auth/refresh", **kw)


def logout(client, **kw):
    return post(client, "/api/auth/logout", **kw)


def logout_all(client, **kw):
    return post(client, "/api/auth/logout-all", **kw)


def set_cookies(res) -> SimpleCookie:
    """The cookies a response sets, by name, with their attributes (path, max-age, httponly, samesite, secure)."""
    jar = SimpleCookie()
    for header in res.headers.get_list("set-cookie"):
        jar.load(header)
    return jar


def cleared(res) -> set[str]:
    """Names of the cookies the response expires."""
    return {name for name, m in set_cookies(res).items() if m["max-age"] == "0"}


def only_cookie(name: str, value: str) -> dict[str, str]:
    """A request header that carries just one cookie: a device that holds exactly that token."""
    return {"Cookie": f"{name}={value}"}
