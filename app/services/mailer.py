"""Invite emails, sent through Resend or any SMTP server. Keys and passwords stay on the server.

`Mailer` is the only thing the invite code knows about: tests swap it for a recording fake, and another provider is
a new class with the same two members. Nothing here writes the invite link or the message body to a log: the link
holds the secret token.
"""
import logging
import smtplib
import ssl
from dataclasses import dataclass
from functools import lru_cache
from email.message import EmailMessage
from html import escape
from typing import Protocol

import httpx

from app.config import Settings, get_settings

log = logging.getLogger("english_tutor")

API = "https://api.resend.com/emails"
TIMEOUT_S = 10.0
INVITE_DAYS = 3  # how long an emailed invite lasts; the email says so, team_service enforces it


class MailError(Exception):
    """The email could not be sent. The message is for the log, never for the player."""


@dataclass(frozen=True)
class InviteMessage:
    subject: str
    text: str
    html: str


def invite_link(base_url: str, token: str) -> str:
    return f"{base_url.rstrip('/')}/invite/{token}"


def _one_line(value: str) -> str:
    return " ".join(value.split())


def build_invite_message(inviter_name: str | None, team_name: str, link: str) -> InviteMessage:
    """Subject, plain text and HTML. Names are the players' own words: the HTML escapes them, and the subject is one line."""
    who = _one_line(inviter_name or "") or "Someone"
    team = _one_line(team_name)
    subject = f"{who} invited you to join {team} on Daily Word"
    lasts = f"The link works for {INVITE_DAYS} days and only once."
    text = (
        f"{who} invited you to join the team {team} on Daily Word, the daily word game.\n\n"
        f"Accept the invite: {link}\n\n"
        "The link opens the site. Sign in with this email address and tap Accept invite.\n"
        f"{lasts}\n\n"
        "Didn't expect this? Ignore this email. Nothing happens unless you accept.\n"
    )
    html = (
        '<div style="font-family:system-ui,-apple-system,Segoe UI,sans-serif;font-size:16px;line-height:1.5;color:#2a2622">'
        f"<p><b>{escape(who)}</b> invited you to join the team <b>{escape(team)}</b> on Daily Word, the daily word game.</p>"
        f'<p><a href="{escape(link, quote=True)}" style="display:inline-block;padding:12px 18px;background:#7a4a2c;'
        'color:#ffffff;border-radius:8px;text-decoration:none;font-weight:600">Accept the invite</a></p>'
        '<p style="font-size:14px;color:#665e55">The button opens the site. Sign in with this email address and tap '
        f"<b>Accept invite</b>. {escape(lasts)}</p>"
        f'<p style="font-size:14px;color:#665e55">Button not working? Paste this into your browser:<br>{escape(link)}</p>'
        '<p style="font-size:14px;color:#665e55">Didn&rsquo;t expect this? Ignore this email. Nothing happens unless you accept.</p>'
        "</div>"
    )
    return InviteMessage(subject, text, html)


class Mailer(Protocol):
    configured: bool  # false: nothing can be sent, so the invite endpoint answers 503 before it stores anything

    def send_invite(self, to: str, message: InviteMessage) -> None:
        """Sends the message to one address, or raises MailError."""
        ...


class ResendMailer:
    def __init__(self, settings: Settings, client: httpx.Client | None = None):
        self._key = settings.resend_api_key
        self._from = settings.mail_from
        self._client = client or httpx.Client(timeout=TIMEOUT_S)
        # The link needs the site's address and the sender a verified domain: without all three the feature is off.
        self.configured = bool(self._key and self._from and settings.app_base_url)

    def send_invite(self, to: str, message: InviteMessage) -> None:
        if not self.configured:
            raise MailError("Email is not configured.")
        try:
            res = self._client.post(
                API,
                headers={"Authorization": f"Bearer {self._key}"},
                json={"from": self._from, "to": [to], "subject": message.subject, "html": message.html, "text": message.text},
            )
        except httpx.HTTPError as e:
            raise MailError(f"Resend request failed: {type(e).__name__}.") from e
        if res.status_code >= 300:
            # The body can echo the request; log the status only.
            log.error("Resend email failed: HTTP %s", res.status_code)
            raise MailError(f"Resend returned HTTP {res.status_code}.")


class SmtpMailer:
    """Any SMTP server (Gmail with an app password works). The password stays on the server and is never logged."""

    def __init__(self, settings: Settings, connect=None):
        self._host, self._port = settings.smtp_host, settings.smtp_port
        self._user, self._password = settings.smtp_user, settings.smtp_password
        self._from = settings.mail_from or settings.smtp_user
        self._connect = connect or self._open
        self.configured = bool(self._host and self._user and self._password and settings.app_base_url)

    def _open(self):
        context = ssl.create_default_context()
        if self._port == 465:
            return smtplib.SMTP_SSL(self._host, self._port, timeout=TIMEOUT_S, context=context)
        server = smtplib.SMTP(self._host, self._port, timeout=TIMEOUT_S)
        server.starttls(context=context)
        return server

    def send_invite(self, to: str, message: InviteMessage) -> None:
        if not self.configured:
            raise MailError("Email is not configured.")
        mail = EmailMessage()
        mail["From"], mail["To"], mail["Subject"] = self._from, to, message.subject  # the subject is already one line
        mail.set_content(message.text)
        mail.add_alternative(message.html, subtype="html")
        try:
            with self._connect() as server:
                server.login(self._user, self._password)
                server.send_message(mail)
        except (smtplib.SMTPException, OSError) as e:
            # The server's reply can echo the address or login; log the kind of failure only.
            log.error("SMTP email failed: %s", type(e).__name__)
            raise MailError(f"SMTP send failed: {type(e).__name__}.") from e


class NullMailer:
    """Used when email is not configured."""

    configured = False

    def send_invite(self, to: str, message: InviteMessage) -> None:
        raise MailError("Email is not configured.")


@lru_cache
def get_mailer() -> Mailer:
    """FastAPI dependency; tests override it with a fake. Cached, so change the settings and clear get_settings AND this."""
    settings = get_settings()
    for mailer in (ResendMailer(settings), SmtpMailer(settings)):
        if mailer.configured:
            return mailer
    return NullMailer()
