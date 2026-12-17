"""Sends one test invite email with the real settings, to check Resend (or SMTP) works before a player is invited.

Run from the english-tutor-be directory:

    UV_PROJECT_ENVIRONMENT=/tmp/resend-check uv run python -m scripts.send_test_invite you@example.com

(the scratch UV_PROJECT_ENVIRONMENT keeps the live .venv untouched). Reads RESEND_API_KEY, MAIL_FROM and APP_BASE_URL (or the SMTP_* settings) from .env or the environment. It creates no
invite and never touches the database: the link in the email is a dummy that opens nothing. It sends to the one
address you type and prints no key, password or real token.
"""
import argparse
import logging
import re
import sys
from collections.abc import Callable, Sequence

from app.config import Settings, get_settings
from app.services.mailer import MailError, Mailer, build_invite_message, describe_mail, get_mailer, invite_link

DUMMY_TOKEN = "TEST-TOKEN-NOT-REAL"
MAX_EMAIL = 320
_EMAIL_SHAPE = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")  # fullmatch, so a trailing newline or header injection fails


def run(recipient: str, settings: Settings, mailer: Mailer, out: Callable[[str], None] = print) -> int:
    """0 when one email was sent, 1 otherwise. Everything it needs is passed in, so tests use a fake mailer."""
    recipient = recipient.strip()
    if len(recipient) > MAX_EMAIL or not _EMAIL_SHAPE.fullmatch(recipient):
        out("Enter a valid email address to send the test to.")
        return 1
    describe_mail(settings)  # logs which provider sends, or which settings (names only) are missing
    if not mailer.configured:
        out("Email is OFF: nothing was sent. The log line above lists the settings that are missing (see .env.example).")
        return 1
    message = build_invite_message("Test sender", "Test team", invite_link(settings.app_base_url, DUMMY_TOKEN))
    try:
        mailer.send_invite(recipient, message)
    except MailError as e:
        out(f"Not sent through {mailer.name}: {e}")
        return 1
    out(f"Sent through {mailer.name} to {recipient}. Check the inbox (and spam). The link in it is a dummy.")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Send one test invite email with the real mail settings.")
    parser.add_argument("recipient", help="the address to send the test to")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format="%(message)s", stream=sys.stdout)
    return run(args.recipient, get_settings(), get_mailer())


if __name__ == "__main__":
    sys.exit(main())
