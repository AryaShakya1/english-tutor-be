"""scripts/send_test_invite.py with a fake mailer, and Resend over a fake HTTP transport (TC-RM01 to TC-RM10)."""
import logging
from pathlib import Path

import httpx
import pytest

from app.config import Settings
from app.services.mailer import NullMailer, ResendMailer, SmtpMailer
from scripts import send_test_invite
from scripts.send_test_invite import DUMMY_TOKEN, run

KEY = "re_SECRETVALUE123"
PASSWORD = "smtp-SECRET"
CONFIGURED = dict(resend_api_key=KEY, mail_from="Cluelly <invites@mail.example.com>", app_base_url="https://app.example")


def settings(**overrides) -> Settings:
    return Settings(_env_file=None, **(CONFIGURED | overrides))  # never read a developer's real .env


class FakeMailer:
    configured = True

    def __init__(self, name="resend", error=None):
        self.name, self.error, self.sent = name, error, []

    def send_invite(self, to, message):
        if self.error:
            raise self.error
        self.sent.append((to, message))


def resend(handler, **overrides) -> ResendMailer:
    return ResendMailer(settings(**overrides), httpx.Client(transport=httpx.MockTransport(handler)))


def go(recipient, cfg=None, mailer=None):
    lines: list[str] = []
    code = run(recipient, cfg or settings(), mailer or FakeMailer(), out=lines.append)
    return code, "\n".join(lines)


def test_one_email_goes_to_the_recipient_through_the_mailer():  # TC-RM01
    mailer = FakeMailer()
    code, _ = go("ana@example.com", mailer=mailer)
    assert code == 0 and len(mailer.sent) == 1
    to, message = mailer.sent[0]
    assert to == "ana@example.com"
    assert "invited you to join" in message.subject and "Cluelly" in message.subject


@pytest.mark.parametrize("name", ["resend", "smtp"])
def test_the_output_names_the_provider_and_the_recipient(name):  # TC-RM02
    code, output = go("ana@example.com", mailer=FakeMailer(name))
    assert code == 0 and name in output and "Sent" in output and "ana@example.com" in output


@pytest.mark.parametrize("base", ["https://app.example", "https://app.example/"])
def test_the_link_is_a_dummy_under_the_app_address(base):  # TC-RM03
    mailer = FakeMailer()
    go("ana@example.com", cfg=settings(app_base_url=base), mailer=mailer)
    assert f"https://app.example/invite/{DUMMY_TOKEN}" in mailer.sent[0][1].text


def test_mail_off_exits_non_zero_and_names_the_missing_settings(caplog):  # TC-RM04
    caplog.set_level(logging.WARNING, logger="english_tutor")
    cfg = Settings(_env_file=None)
    code, output = go("ana@example.com", cfg=cfg, mailer=NullMailer())
    assert code == 1 and "OFF" in output
    for name in ("RESEND_API_KEY", "MAIL_FROM", "APP_BASE_URL"):
        assert name in caplog.text


@pytest.mark.parametrize("bad", ["not-an-email", "", "a@b", "x@y.z\nBcc: v@w.z", "a b@c.de", "a@" + "b" * 330 + ".com"])
def test_a_bad_recipient_is_refused_before_anything_is_sent(bad):  # TC-RM05
    mailer = FakeMailer()
    code, output = go(bad, mailer=mailer)
    assert code == 1 and "valid email address" in output and mailer.sent == []


def test_surrounding_whitespace_is_stripped_and_the_clean_address_is_used():  # TC-RM05
    mailer = FakeMailer()
    code, _ = go("  ana@example.com\n", mailer=mailer)
    assert code == 0 and mailer.sent[0][0] == "ana@example.com"


def test_resend_refusing_the_domain_exits_non_zero_with_the_reason_and_no_key():  # TC-RM06
    def handler(request):
        body = {"name": "validation_error", "message": f"The mail.example.com domain is not verified. {KEY}"}
        return httpx.Response(403, json=body)

    code, output = go("ana@example.com", mailer=resend(handler))
    assert code == 1 and "HTTP 403" in output and "not verified" in output
    assert KEY not in output and "Traceback" not in output


def test_an_unreachable_resend_exits_non_zero_without_the_key():  # TC-RM07
    def handler(request):
        raise httpx.ConnectError(f"boom {KEY}")

    code, output = go("ana@example.com", mailer=resend(handler))
    assert code == 1 and "could not be reached" in output and KEY not in output


def test_a_missing_recipient_is_a_usage_error():  # TC-RM07
    with pytest.raises(SystemExit) as stop:
        send_test_invite.main([])
    assert stop.value.code == 2


def test_no_secret_appears_in_output_or_logs_on_any_outcome(capsys, caplog):  # TC-RM08
    caplog.set_level(logging.DEBUG)
    both = settings(smtp_host="smtp.example.com", smtp_user="u@example.com", smtp_password=PASSWORD)
    ok = httpx.MockTransport(lambda request: httpx.Response(200, json={"id": "1"}))
    refused = httpx.MockTransport(lambda request: httpx.Response(401, json={"name": "x", "message": f"bad key {KEY}"}))

    def smtp_down():
        raise OSError(f"cannot connect {PASSWORD}")

    outputs = [go("ana@example.com", cfg=both, mailer=ResendMailer(both, httpx.Client(transport=t)))[1] for t in (ok, refused)]
    outputs.append(go("ana@example.com", cfg=both, mailer=SmtpMailer(both, connect=smtp_down))[1])
    captured = capsys.readouterr()
    everything = "\n".join(outputs) + captured.out + captured.err + caplog.text
    assert KEY not in everything and PASSWORD not in everything
    assert "HTTP 401" in outputs[1] and "cannot connect" in outputs[2]  # the reasons still show, minus the secrets


def test_the_startup_line_lists_setting_names_only(caplog):  # TC-RM09
    caplog.set_level(logging.WARNING, logger="english_tutor")
    go("ana@example.com", cfg=settings(), mailer=FakeMailer())
    assert "RESEND" in caplog.text
    assert KEY not in caplog.text and "/invite/" not in caplog.text and "mail.example.com" not in caplog.text


def test_it_runs_with_an_unreachable_database_and_creates_no_invite(monkeypatch, settings_cache, capsys):  # TC-RM10
    for name, value in {
        "DATABASE_URL": "postgresql+psycopg://x:x@127.0.0.1:1/x",
        "RESEND_API_KEY": KEY,
        "MAIL_FROM": "Cluelly <invites@mail.example.com>",
        "APP_BASE_URL": "https://app.example",
    }.items():
        monkeypatch.setenv(name, value)
    mailer = FakeMailer()
    monkeypatch.setattr(send_test_invite, "get_mailer", lambda: mailer)
    assert send_test_invite.main(["ana@example.com"]) == 0
    assert len(mailer.sent) == 1 and "Sent" in capsys.readouterr().out
    assert "app.db" not in Path(send_test_invite.__file__).read_text()  # the script never imports the database layer
