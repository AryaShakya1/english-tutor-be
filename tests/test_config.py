"""Startup configuration (TC-A51)."""
import pytest

from app.config import Settings
from app.main import create_app


@pytest.mark.parametrize("value", ["", "   ", "too-short", "x" * 31])
def test_the_app_refuses_to_start_without_a_jwt_secret(monkeypatch, settings_cache, value):  # TC-A51
    monkeypatch.setenv("JWT_SECRET", value)
    with pytest.raises(RuntimeError, match="JWT_SECRET"):
        create_app()


def test_the_app_starts_when_a_jwt_secret_is_set(monkeypatch, settings_cache):  # TC-A51
    monkeypatch.setenv("JWT_SECRET", "x" * 32)  # 32 is the shortest accepted
    assert create_app() is not None


def test_auth_settings_have_the_documented_defaults(monkeypatch):
    for name in ("JWT_SECRET", "GOOGLE_CLIENT_ID", "ACCESS_TOKEN_TTL_SECONDS", "REFRESH_TOKEN_TTL_DAYS", "COOKIE_SECURE"):
        monkeypatch.delenv(name, raising=False)
    s = Settings(_env_file=None)
    assert s.jwt_secret == "" and s.google_client_id == ""
    assert s.access_token_ttl_seconds == 900 and s.refresh_token_ttl_days == 30
    assert s.cookie_secure is True
