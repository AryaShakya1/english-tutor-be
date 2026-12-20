"""Shared fixtures: a real Postgres test database, a frozen clock and a TestClient.

Start the database first: `docker compose up -d db` (host port 5434).
"""
import os
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import jwt
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import MetaData, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql+psycopg://english_tutor:english_tutor@localhost:5434/english_tutor_test",
)
# The app reads DATABASE_URL, so point it at the test database before the app is imported.
os.environ["DATABASE_URL"] = TEST_DATABASE_URL
# The app refuses to start without a JWT secret. The test client speaks plain http, where a `Secure` cookie is
# never sent back, so the suite runs with it off; the cookie tests that check the flag turn it on themselves.
os.environ["JWT_SECRET"] = "test-secret-not-for-production-" + "0123456789" * 4
os.environ["COOKIE_SECURE"] = "false"
os.environ["GOOGLE_CLIENT_ID"] = ""
os.environ["AUDIO_ENABLED"] = "true"  # the speech tests expect audio on, whatever a developer's own .env says

from fastapi.testclient import TestClient  # noqa: E402

from app.api.cookies import ACCESS_COOKIE  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.db.models import User  # noqa: E402
from app.db.session import get_engine  # noqa: E402
from app.main import create_app  # noqa: E402
from app.services.mailer import MailError, get_mailer  # noqa: E402
from app.services.player_service import create_player_for_user  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


def alembic_config() -> Config:
    # env.py reads DATABASE_URL (already pointed at the test database above)
    return Config(str(ROOT / "alembic.ini"))


DEFAULT_NOW = datetime(2026, 12, 2, 6, 0, tzinfo=UTC)  # Nepal 11:45 on the first day of the cluster schedule, day D


class Clock:
    """A mutable clock; `now()` is what the app sees."""

    def __init__(self, at: datetime = DEFAULT_NOW):
        self.at = at

    def set(self, at: datetime) -> None:
        self.at = at

    def now(self) -> datetime:
        return self.at


@pytest.fixture(scope="session")
def engine():
    # clean_db truncates every table, so never point the suite at a non-test database.
    db_name = make_url(TEST_DATABASE_URL).database or ""
    if not db_name.endswith("_test"):
        pytest.exit(f"Refusing to run: TEST_DATABASE_URL database {db_name!r} must end with '_test'.", returncode=2)
    eng = create_engine(TEST_DATABASE_URL)
    try:
        with eng.connect() as conn:
            conn.execute(text("SELECT 1"))
    except OperationalError as e:
        pytest.fail(
            "Test database is not reachable. Start it with `docker compose up -d db` "
            f"(or set TEST_DATABASE_URL).\n{e}"
        )
    command.upgrade(alembic_config(), "head")
    yield eng
    eng.dispose()


@pytest.fixture(autouse=True)
def clean_db(engine):
    """Empties every table (except Alembic's) before each test."""
    meta = MetaData()
    meta.reflect(bind=engine)
    names = [t.name for t in meta.sorted_tables if t.name != "alembic_version"]
    if names:
        with engine.begin() as conn:
            conn.execute(text("TRUNCATE " + ", ".join(f'"{n}"' for n in names) + " RESTART IDENTITY CASCADE"))
    from app.services.rankings_service import clear_cache

    clear_cache()  # the ranked lists are kept for a minute per process; every test starts without them


@pytest.fixture
def settings_cache():
    """Settings are cached for the process; clear them around a test that changes the environment."""
    from app.config import get_settings

    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def settings_env(monkeypatch):
    """Returns `set(**values)`: sets settings through the environment (e.g. cookie_secure=True) and drops the cached
    settings so the next request sees them. Everything is put back after the test."""
    from app.config import get_settings

    def set_values(**values) -> None:
        for name, value in values.items():
            monkeypatch.setenv(name.upper(), str(value))
        get_settings.cache_clear()

    yield set_values
    monkeypatch.undo()
    get_settings.cache_clear()


@pytest.fixture
def clock() -> Clock:
    return Clock()


class RecordingMailer:
    """Stands in for the real mailer: records every email instead of sending it. `fail` makes the next sends fail."""

    configured = True
    name = "test"

    def __init__(self):
        self.sent: list[tuple[str, object]] = []
        self.fail = False

    def send(self, to, message):
        if self.fail:
            raise MailError("The mail provider is down.")
        self.sent.append((to, message))

    send_invite = send

    def token(self, to: str | None = None) -> str:
        """The verification token in the last email (to `to`, if given): the API never returns it."""
        import re

        mail = [m for t, m in self.sent if to is None or t == to][-1]
        return re.search(r"/verify-email/([\w-]+)", mail.text).group(1)


def _with_mailer(app) -> RecordingMailer:
    mailer = RecordingMailer()
    app.dependency_overrides[get_mailer] = lambda: mailer
    return mailer


@pytest.fixture
def client(engine, clock: Clock):
    with TestClient(create_app(now=clock.now), raise_server_exceptions=False) as c:
        c.mailer = _with_mailer(c.app)
        yield c


@pytest.fixture
def make_client(engine, clock):
    """Makes more clients on the same database and clock: each is its own device with its own cookie jar."""
    made = []

    def _make() -> TestClient:
        c = TestClient(create_app(now=clock.now), raise_server_exceptions=False)
        c.mailer = _with_mailer(c.app)
        made.append(c)
        return c

    yield _make
    for c in made:
        c.close()


@dataclass(frozen=True)
class SignedIn:
    user_id: uuid.UUID
    player_id: uuid.UUID
    headers: dict[str, str]  # a Cookie header the API accepts as this user


def sign_in_new_user(email: str | None = None, name: str | None = None, picture: str | None = None) -> SignedIn:
    """A user and their player, written straight to the database, with a ready-made session cookie.

    This is test scaffolding: the sign-up and login flows have their own tests. The token lives for ten years
    because some tests move the frozen clock days ahead (the Nepal-midnight rollover) and must stay signed in.
    """
    with Session(get_engine()) as s:
        user = User(email=email or f"{uuid.uuid4().hex}@example.com", name=name, email_verified=True, picture=picture)
        s.add(user)
        s.flush()
        player = create_player_for_user(s, user)
        s.commit()
        user_id, player_id = user.id, player.id
    issued = int(DEFAULT_NOW.timestamp())
    token = jwt.encode(
        {"sub": str(user_id), "iat": issued, "exp": issued + 10 * 365 * 86400, "jti": uuid.uuid4().hex},
        get_settings().jwt_secret,
        algorithm="HS256",
    )
    return SignedIn(user_id, player_id, {"Cookie": f"{ACCESS_COOKIE}={token}"})


@pytest.fixture
def signed_in() -> SignedIn:
    return sign_in_new_user()


@pytest.fixture
def player_id(signed_in: SignedIn) -> str:
    return str(signed_in.player_id)


@pytest.fixture
def headers(signed_in: SignedIn) -> dict[str, str]:
    return signed_in.headers
