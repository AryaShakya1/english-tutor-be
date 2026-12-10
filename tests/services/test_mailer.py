"""The invite email and the Resend client against a fake HTTP transport (TC-009, TC-066)."""
import json
import logging

import httpx
import pytest

from app.config import Settings
from app.services.mailer import (
    InviteMessage,
    MailError,
    NullMailer,
    ResendMailer,
    build_invite_message,
    get_mailer,
    invite_link,
)

CONFIGURED = dict(resend_api_key="re_test", mail_from="Daily Word <invites@example.com>", app_base_url="https://app.example")
LINK = "https://app.example/invite/SECRET-TOKEN_1"


def mailer(handler, **overrides) -> ResendMailer:
    cfg = Settings(_env_file=None, **(CONFIGURED | overrides))  # never read a developer's real .env in tests
    return ResendMailer(cfg, httpx.Client(transport=httpx.MockTransport(handler)))


def message() -> InviteMessage:
    return build_invite_message("Asha", "Word Wizards", LINK)


# ---------------------------------------------------------------- the message (TC-009)


def test_the_message_names_the_inviter_and_team_and_carries_the_link_and_the_limits():  # TC-009
    m = message()
    assert m.subject == "Asha invited you to join Word Wizards on Daily Word"
    for body in (m.text, m.html):
        assert LINK in body and "Asha" in body and "Word Wizards" in body
        assert "3 days" in body and "once" in body
    assert f'href="{LINK}"' in m.html


def test_names_are_escaped_in_the_html_and_cannot_break_the_subject():  # TC-009
    m = build_invite_message("<b>Eve</b>", 'Evil "Team"\r\nBcc: x@y.z', LINK)
    assert "<b>Eve</b>" not in m.html and "&lt;b&gt;Eve&lt;/b&gt;" in m.html
    assert "\n" not in m.subject and "\r" not in m.subject
    assert 'Evil "Team" Bcc: x@y.z' in m.subject


def test_a_link_with_markup_characters_cannot_leave_the_href():  # TC-009
    m = build_invite_message("Asha", "T", 'https://a.example/invite/x"onmouseover="y')
    assert 'href="https://a.example/invite/x&quot;onmouseover=&quot;y"' in m.html


def test_a_missing_inviter_name_reads_as_someone():  # TC-009
    assert build_invite_message(None, "Word Wizards", LINK).subject.startswith("Someone invited you")
    assert build_invite_message("   ", "Word Wizards", LINK).subject.startswith("Someone invited you")


@pytest.mark.parametrize("base", ["https://app.example", "https://app.example/", "https://app.example///"])
def test_the_link_never_doubles_the_slash(base):  # TC-009
    assert invite_link(base, "abc") == "https://app.example/invite/abc"


# ---------------------------------------------------------------- Resend


def test_the_request_goes_to_resend_with_the_key_sender_recipient_and_both_bodies():
    seen: list[httpx.Request] = []

    def handler(req):
        seen.append(req)
        return httpx.Response(200, json={"id": "abc"})

    mailer(handler).send_invite("sam@example.com", message())
    req = seen[0]
    assert req.method == "POST" and str(req.url) == "https://api.resend.com/emails"
    assert req.headers["authorization"] == "Bearer re_test"
    body = json.loads(req.content)
    assert body["from"] == "Daily Word <invites@example.com>" and body["to"] == ["sam@example.com"]
    assert body["subject"] == message().subject and LINK in body["html"] and LINK in body["text"]


@pytest.mark.parametrize("status", [400, 401, 403, 422, 429, 500, 503])
def test_an_error_answer_raises_mail_error_and_logs_the_status_but_not_the_link(status, caplog):
    caplog.set_level(logging.DEBUG)
    with pytest.raises(MailError):
        mailer(lambda r: httpx.Response(status, json={"message": f"echo {LINK}"})).send_invite("sam@example.com", message())
    assert f"HTTP {status}" in caplog.text
    assert "SECRET-TOKEN" not in caplog.text


def test_a_network_failure_raises_mail_error():
    def handler(req):
        raise httpx.ConnectTimeout("slow")

    with pytest.raises(MailError, match="ConnectTimeout"):
        mailer(handler).send_invite("sam@example.com", message())


@pytest.mark.parametrize("missing", ["resend_api_key", "mail_from", "app_base_url"])
def test_without_any_one_of_the_three_settings_nothing_is_sent(missing):  # TC-066
    calls = []
    m = mailer(lambda r: (calls.append(r), httpx.Response(200))[1], **{missing: ""})
    assert m.configured is False
    with pytest.raises(MailError):
        m.send_invite("sam@example.com", message())
    assert calls == []


def test_the_null_mailer_is_not_configured_and_refuses():  # TC-012
    assert NullMailer().configured is False
    with pytest.raises(MailError):
        NullMailer().send_invite("sam@example.com", message())


# ---------------------------------------------------------------- the dependency


def test_get_mailer_is_real_when_configured_and_null_when_not(settings_env):  # TC-012, TC-066
    from app.config import get_settings

    get_mailer.cache_clear()
    try:
        settings_env(RESEND_API_KEY="", MAIL_FROM="", APP_BASE_URL="")
        assert isinstance(get_mailer(), NullMailer)
        get_mailer.cache_clear()
        settings_env(**{k.upper(): v for k, v in CONFIGURED.items()})
        assert isinstance(get_mailer(), ResendMailer) and get_mailer().configured
    finally:
        get_mailer.cache_clear()
        get_settings.cache_clear()
