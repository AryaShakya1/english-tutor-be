""".env.example is a template: the mail settings stay empty, because a real key once got a push rejected (TC-RM11)."""
import re
from pathlib import Path

import pytest

TEMPLATE = Path(__file__).resolve().parents[1] / ".env.example"
MAIL_SETTINGS = ("RESEND_API_KEY", "MAIL_FROM", "APP_BASE_URL", "SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD")


def values() -> dict[str, str]:
    found = {}
    for line in TEMPLATE.read_text().splitlines():
        if line.strip() and not line.lstrip().startswith("#") and "=" in line:
            name, _, value = line.partition("=")
            found[name.strip()] = value.strip()
    return found


@pytest.mark.parametrize("name", MAIL_SETTINGS)
def test_each_mail_setting_is_listed_and_empty_or_a_placeholder(name):  # TC-RM11
    env = values()
    assert name in env
    assert env[name] == "" or re.search(r"[<>]|example", env[name]), f"{name} holds a real-looking value"


def test_nothing_in_the_template_looks_like_a_resend_key():  # TC-RM11
    assert not re.search(r"\bre_[A-Za-z0-9]{8,}", TEMPLATE.read_text())


def test_the_comments_point_to_the_mail_subdomain_sender():  # TC-RM11
    text = TEMPLATE.read_text()
    assert "invites@mail." in text and "scripts.send_test_invite" in text
