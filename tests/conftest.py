"""Shared fixtures: a real Postgres test database, a frozen clock and a TestClient.

Start the database first: `docker compose up -d db` (host port 5434).
"""
import os
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import MetaData, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError

TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql+psycopg://english_tutor:english_tutor@localhost:5434/english_tutor_test",
)
# The app reads DATABASE_URL, so point it at the test database before the app is imported.
os.environ["DATABASE_URL"] = TEST_DATABASE_URL

from fastapi.testclient import TestClient  # noqa: E402

from app.main import create_app  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


def alembic_config() -> Config:
    # env.py reads DATABASE_URL (already pointed at the test database above)
    return Config(str(ROOT / "alembic.ini"))


DEFAULT_NOW = datetime(2026, 11, 24, 6, 0, tzinfo=UTC)  # Nepal 11:45, day D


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


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def client(engine, clock: Clock):
    with TestClient(create_app(now=clock.now), raise_server_exceptions=False) as c:
        yield c


@pytest.fixture
def player_id() -> str:
    return str(uuid.uuid4())


@pytest.fixture
def headers(player_id: str) -> dict[str, str]:
    return {"X-Player-Id": player_id}
