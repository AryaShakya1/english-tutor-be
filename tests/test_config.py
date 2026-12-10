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


# ---------------------------------------------------------------- the audio switch (TC-F04, TC-F08)


@pytest.mark.parametrize("value", ["false", "False", "0", "no", "OFF"])
def test_audio_is_off_for_the_off_values(settings_env, value):  # TC-F04
    settings_env(audio_enabled=value)
    from app.config import get_settings

    assert get_settings().audio_enabled is False


@pytest.mark.parametrize("value", ["true", "True", "1", "yes", "on", "", "   "])  # a blank line is the same as no line
def test_audio_is_on_for_the_on_values(settings_env, value):  # TC-F04
    settings_env(audio_enabled=value)
    from app.config import get_settings

    assert get_settings().audio_enabled is True


def test_audio_is_on_when_the_variable_is_unset(monkeypatch):  # TC-F04
    monkeypatch.delenv("AUDIO_ENABLED", raising=False)
    assert Settings(_env_file=None).audio_enabled is True


def test_the_example_env_file_ships_with_audio_off_and_says_what_it_does():  # TC-F08
    from pathlib import Path

    lines = (Path(__file__).resolve().parent.parent / ".env.example").read_text(encoding="utf-8").splitlines()
    i = lines.index("AUDIO_ENABLED=false")
    assert lines[i - 1].startswith("#") and any("ElevenLabs is never called" in line for line in lines[max(0, i - 6) : i])


# ---------------------------------------------------------------- email invites (TC-066)


def test_email_settings_default_to_off(monkeypatch):  # TC-066
    for name in ("RESEND_API_KEY", "MAIL_FROM", "APP_BASE_URL"):
        monkeypatch.delenv(name, raising=False)
    s = Settings(_env_file=None)
    assert (s.resend_api_key, s.mail_from, s.app_base_url) == ("", "", "")


def test_the_app_starts_without_email_settings(monkeypatch, settings_cache):  # TC-066
    monkeypatch.setenv("JWT_SECRET", "x" * 32)
    for name in ("RESEND_API_KEY", "MAIL_FROM", "APP_BASE_URL"):
        monkeypatch.delenv(name, raising=False)
    assert create_app() is not None


def test_the_example_env_file_documents_the_email_settings():  # TC-066
    from pathlib import Path

    text = (Path(__file__).resolve().parent.parent / ".env.example").read_text(encoding="utf-8")
    for name in ("RESEND_API_KEY=", "MAIL_FROM=", "APP_BASE_URL=", "SMTP_HOST=", "SMTP_USER=", "SMTP_PASSWORD="):
        assert f"\n{name}" in text
