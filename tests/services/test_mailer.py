"""The invite email and the Resend client against a fake HTTP transport (TC-009, TC-066)."""
import json
import logging
import smtplib

import httpx
import pytest

from app.config import Settings
from app.services.mailer import (
    InviteMessage,
    MailError,
    NullMailer,
    ResendMailer,
    SmtpMailer,
    describe_mail,
    build_invite_message,
    build_verification_message,
    verification_link,
    get_mailer,
    invite_link,
)

CONFIGURED = dict(resend_api_key="re_test", mail_from="Cluelly <invites@example.com>", app_base_url="https://app.example")
LINK = "https://app.example/invite/SECRET-TOKEN_1"


def mailer(handler, **overrides) -> ResendMailer:
    cfg = Settings(_env_file=None, **(CONFIGURED | overrides))  # never read a developer's real .env in tests
    return ResendMailer(cfg, httpx.Client(transport=httpx.MockTransport(handler)))


def message() -> InviteMessage:
    return build_invite_message("Asha", "Word Wizards", LINK)


# ---------------------------------------------------------------- the message (TC-009)


def test_the_message_names_the_inviter_and_team_and_carries_the_link_and_the_limits():  # TC-009
    m = message()
    assert m.subject == "Asha invited you to join Word Wizards on Cluelly"
    for body in (m.text, m.html):
        assert LINK in body and "Asha" in body and "Word Wizards" in body
        assert "3 days" in body and "once" in body
    assert f'href="{LINK}"' in m.html


def test_the_bodies_say_cluelly_and_never_daily_word():  # TC-065
    m = message()
    for body in (m.subject, m.text, m.html):
        assert "Cluelly" in body and "Daily" + " Word" not in body  # split, so the branding scan does not match this file


def test_the_html_uses_the_cluelly_colours_inline_and_none_of_the_old_ones():  # TC-066
    html = message().html
    assert "background:#1e3347" in html and "color:#ffffff" in html
    assert "color:#1e3347" in html and "color:#556a7b" in html
    for old in ("#7a4a2c", "#2a2622", "#665e55"):
        assert old not in html
    assert "var(" not in html  # an email client has no CSS variables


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
    assert body["from"] == "Cluelly <invites@example.com>" and body["to"] == ["sam@example.com"]
    assert body["subject"] == message().subject and LINK in body["html"] and LINK in body["text"]


@pytest.mark.parametrize("status", [400, 401, 403, 422, 429, 500, 503])
def test_an_error_answer_raises_mail_error_that_names_the_status_but_never_the_link(status, caplog):
    caplog.set_level(logging.DEBUG)
    with pytest.raises(MailError) as e:
        mailer(lambda r: httpx.Response(status, json={"message": f"echo {LINK}"})).send_invite("sam@example.com", message())
    assert f"HTTP {status}" in str(e.value)
    assert "SECRET-TOKEN" not in str(e.value) + caplog.text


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


# ---------------------------------------------------------------- SMTP (Gmail with an app password, or any server)

SMTP = dict(smtp_host="smtp.example.com", smtp_user="me@example.com", smtp_password="app-password-1", app_base_url="https://app.example")


class FakeServer:
    def __init__(self, fail=None):
        self.fail, self.logins, self.sent = fail, [], []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def login(self, user, password):
        if self.fail:
            raise self.fail
        self.logins.append((user, password))

    def send_message(self, mail):
        self.sent.append(mail)


def smtp(server, **overrides) -> SmtpMailer:
    return SmtpMailer(Settings(_env_file=None, **(SMTP | overrides)), connect=lambda: server)


def test_smtp_sends_one_multipart_message_from_the_login_address_by_default():
    server = FakeServer()
    smtp(server).send_invite("sam@example.com", message())
    assert server.logins == [("me@example.com", "app-password-1")]
    (mail,) = server.sent
    assert mail["To"] == "sam@example.com" and mail["From"] == "me@example.com" and mail["Subject"] == message().subject
    assert LINK in mail.get_body(("plain",)).get_content() and LINK in mail.get_body(("html",)).get_content()


def test_smtp_uses_mail_from_when_it_is_set():
    server = FakeServer()
    smtp(server, mail_from="Cluelly <me@example.com>").send_invite("sam@example.com", message())
    assert server.sent[0]["From"] == "Cluelly <me@example.com>"


@pytest.mark.parametrize("missing", ["smtp_host", "smtp_user", "smtp_password", "app_base_url"])
def test_smtp_is_off_unless_everything_is_set(missing):
    m = smtp(FakeServer(), **{missing: ""})
    assert m.configured is False
    with pytest.raises(MailError):
        m.send_invite("sam@example.com", message())


@pytest.mark.parametrize("error", [smtplib.SMTPAuthenticationError(535, b"bad login me@example.com app-password-1"), ConnectionRefusedError("no route")])
def test_smtp_failures_become_mail_errors_and_log_neither_the_reply_nor_the_password(error, caplog):
    with caplog.at_level(logging.DEBUG), pytest.raises(MailError) as e:
        smtp(FakeServer(fail=error)).send_invite("sam@example.com", message())
    shown = caplog.text + str(e.value)
    assert "app-password-1" not in shown and "sam@example.com" not in shown and LINK not in shown


def test_get_mailer_picks_smtp_when_only_smtp_is_set_and_resend_when_both(settings_env):
    from app.config import get_settings

    get_mailer.cache_clear()
    try:
        settings_env(RESEND_API_KEY="", MAIL_FROM="", **{k.upper(): v for k, v in SMTP.items()})
        assert isinstance(get_mailer(), SmtpMailer)
        get_mailer.cache_clear()
        settings_env(RESEND_API_KEY="re_test", MAIL_FROM="Cluelly <invites@example.com>")
        assert isinstance(get_mailer(), ResendMailer)
    finally:
        get_mailer.cache_clear()
        get_settings.cache_clear()


# ---------------------------------------------------------------- what the log says


def test_resend_failures_log_resends_own_reason_without_the_key_the_address_or_the_link():
    body = {"name": "validation_error", "message": f"The gmail.com domain is not verified. re_test sam@example.com {LINK}"}
    with pytest.raises(MailError) as e:
        mailer(lambda r: httpx.Response(403, json=body)).send_invite("sam@example.com", message())
    shown = str(e.value)
    assert "HTTP 403" in shown and "validation_error" in shown and "domain is not verified" in shown
    assert "re_test" not in shown and "sam@example.com" not in shown and "SECRET-TOKEN" not in shown


def test_resend_failures_without_a_json_body_still_say_the_status():
    with pytest.raises(MailError) as e:
        mailer(lambda r: httpx.Response(502, text="<html>bad gateway</html>")).send_invite("sam@example.com", message())
    assert "HTTP 502" in str(e.value)


def test_smtp_failures_log_the_servers_reply_without_the_password_login_or_address():
    reply = b"5.7.8 Username and Password not accepted for me@example.com app-password-1 sam@example.com"
    with pytest.raises(MailError) as e:
        smtp(FakeServer(fail=smtplib.SMTPAuthenticationError(535, reply))).send_invite("sam@example.com", message())
    shown = str(e.value)
    assert "SMTPAuthenticationError 535" in shown and "Username and Password not accepted" in shown and "smtp.example.com:587" in shown
    assert "app-password-1" not in shown and "me@example.com" not in shown and "sam@example.com" not in shown


def test_a_network_failure_says_what_went_wrong():
    with pytest.raises(MailError) as e:
        smtp(FakeServer(fail=ConnectionRefusedError(111, "Connection refused"))).send_invite("sam@example.com", message())
    assert "ConnectionRefusedError" in str(e.value) and "Connection refused" in str(e.value)


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        (dict(), ["OFF", "RESEND_API_KEY, MAIL_FROM, APP_BASE_URL", "SMTP_HOST, SMTP_USER, SMTP_PASSWORD, APP_BASE_URL"]),
        (CONFIGURED | SMTP, ["using RESEND", "SMTP_* settings are ignored", "empty it"]),
        (CONFIGURED, ["using RESEND"]),
        (SMTP, ["using SMTP via smtp.example.com:587"]),
        (SMTP | dict(smtp_password=""), ["OFF", "SMTP is missing: SMTP_PASSWORD"]),
    ],
)
def test_the_startup_line_names_the_provider_or_the_missing_settings_and_no_values(values, expected, caplog):
    with caplog.at_level(logging.INFO, logger="english_tutor"):
        describe_mail(Settings(_env_file=None, **values))
    for part in expected:
        assert part in caplog.text
    for secret in ("re_test", "app-password-1", "me@example.com", "invites@example.com"):
        assert secret not in caplog.text


# ---------------------------------------------------------------- the verification email (TC-035, TC-036, TC-040)

VERIFY_LINK = "https://app.example/verify-email/SECRET-TOKEN_1"


def test_the_verification_message_carries_the_link_and_the_limits():  # TC-035
    m = build_verification_message("Asha", VERIFY_LINK)
    assert m.subject == "Confirm your email for Cluelly"
    for body in (m.text, m.html):
        assert VERIFY_LINK in body and "24 hours" in body and "once" in body and "Cluelly" in body
    assert f'href="{VERIFY_LINK}"' in m.html and m.html.count(VERIFY_LINK) == 2  # the button and the pasteable copy
    assert m.text.count(VERIFY_LINK) == 1
    assert "#1e3347" in m.html and "var(--" not in m.html  # inline hex: email clients ignore CSS variables


def test_a_name_with_markup_is_escaped_and_a_missing_one_is_fine():  # TC-035
    m = build_verification_message("<b>Asha</b> & co", VERIFY_LINK)
    assert "<b>Asha</b>" not in m.html and "&lt;b&gt;Asha&lt;/b&gt; &amp; co" in m.html
    assert build_verification_message(None, VERIFY_LINK).text.startswith("Hi,\n")
    assert "\n" not in build_verification_message("A\nB", VERIFY_LINK).text.split("\n")[0].replace("Hi A B,", "")


def test_the_verification_link_is_built_from_the_site_address():
    assert verification_link("https://app.example/", "abc") == "https://app.example/verify-email/abc"


def test_every_mailer_has_send_and_send_invite_does_the_same(caplog):  # TC-040
    sent = []

    def handler(request):
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"id": "x"})

    m = build_verification_message("Asha", VERIFY_LINK)
    mailer(handler).send("sam@example.com", m)
    mailer(handler).send_invite("sam@example.com", m)
    assert sent[0] == sent[1] and sent[0]["to"] == ["sam@example.com"]
    for null in (NullMailer().send, NullMailer().send_invite):
        with pytest.raises(MailError):
            null("sam@example.com", m)


def test_a_provider_error_that_echoes_a_verification_link_is_scrubbed():  # TC-034
    with pytest.raises(MailError) as e:
        mailer(lambda r: httpx.Response(422, json={"name": "validation_error", "message": f"echo {VERIFY_LINK}"})).send(
            "sam@example.com", build_verification_message("Asha", VERIFY_LINK)
        )
    assert "SECRET-TOKEN_1" not in str(e.value) and "<link>" in str(e.value)
