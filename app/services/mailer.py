"""Invite and verification emails, sent through Resend or any SMTP server. Keys and passwords stay on the server.

`Mailer` is the only thing the email code knows about: tests swap it for a recording fake, and another provider is
a new class with the same two members. Nothing here writes a link or the message body to a log: the link
holds the secret token.
"""
import logging
import re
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
VERIFY_HOURS = 24  # how long a verification link lasts; the email says so, verification_service enforces it


class MailError(Exception):
    """The email could not be sent. The message is for the log, never for the player."""


def _safe(text: object, *secrets: str, limit: int = 200) -> str:
    """A provider's words for the log: one line, short, with the invite or verification link and any secret or address taken out."""
    out = " ".join(str(text).split())
    out = re.sub(r"\S*/(?:invite|verify-email)/\S+", "<link>", out)
    for secret in secrets:
        if secret:
            out = out.replace(secret, "<hidden>")
    return out[:limit]


@dataclass(frozen=True)
class MailMessage:
    subject: str
    text: str
    html: str


InviteMessage = MailMessage  # the name the invite code and its tests already use


def invite_link(base_url: str, token: str) -> str:
    return f"{base_url.rstrip('/')}/invite/{token}"


def _one_line(value: str) -> str:
    return " ".join(value.split())


def build_invite_message(inviter_name: str | None, team_name: str, link: str) -> MailMessage:
    """Subject, plain text and HTML. Names are the players' own words: the HTML escapes them, and the subject is one line."""
    who = _one_line(inviter_name or "") or "Someone"
    team = _one_line(team_name)
    subject = f"{who} invited you to join {team} on Cluelly"
    lasts = f"The link works for {INVITE_DAYS} days and only once."
    text = (
        f"{who} invited you to join the team {team} on Cluelly, the clue-by-clue word game for a sharper mind.\n\n"
        f"Accept the invite: {link}\n\n"
        "The link opens the site. Sign in with this email address and tap Accept invite.\n"
        f"{lasts}\n\n"
        "Didn't expect this? Ignore this email. Nothing happens unless you accept.\n"
    )
    html = (
        '<div style="font-family:system-ui,-apple-system,Segoe UI,sans-serif;font-size:16px;line-height:1.5;color:#1e3347">'
        f"<p><b>{escape(who)}</b> invited you to join the team <b>{escape(team)}</b> on Cluelly, the clue-by-clue word game for a sharper mind.</p>"
        f'<p><a href="{escape(link, quote=True)}" style="display:inline-block;padding:12px 18px;background:#1e3347;'
        'color:#ffffff;border-radius:8px;text-decoration:none;font-weight:600">Accept the invite</a></p>'
        '<p style="font-size:14px;color:#556a7b">The button opens the site. Sign in with this email address and tap '
        f"<b>Accept invite</b>. {escape(lasts)}</p>"
        f'<p style="font-size:14px;color:#556a7b">Button not working? Paste this into your browser:<br>{escape(link)}</p>'
        '<p style="font-size:14px;color:#556a7b">Didn&rsquo;t expect this? Ignore this email. Nothing happens unless you accept.</p>'
        "</div>"
    )
    return MailMessage(subject, text, html)


def verification_link(base_url: str, token: str) -> str:
    return f"{base_url.rstrip('/')}/verify-email/{token}"


def build_verification_message(name: str | None, link: str) -> MailMessage:
    """Subject, plain text and HTML. The name is the player's own word: the HTML escapes it."""
    who = _one_line(name or "")
    hello = f"Hi {who}," if who else "Hi,"
    subject = "Confirm your email for Cluelly"
    lasts = f"The link works for {VERIFY_HOURS} hours and only once."
    text = (
        f"{hello}\n\n"
        "Welcome to Cluelly, the clue-by-clue word game for a sharper mind. Confirm that this is your email address to start playing.\n\n"
        f"Confirm your email: {link}\n\n"
        f"{lasts}\n\n"
        "Didn't sign up? Ignore this email. No account is usable until the address is confirmed.\n"
    )
    html = (
        '<div style="font-family:system-ui,-apple-system,Segoe UI,sans-serif;font-size:16px;line-height:1.5;color:#1e3347">'
        f"<p>{escape(hello)}</p>"
        "<p>Welcome to Cluelly, the clue-by-clue word game for a sharper mind. Confirm that this is your email address to start playing.</p>"
        f'<p><a href="{escape(link, quote=True)}" style="display:inline-block;padding:12px 18px;background:#1e3347;'
        'color:#ffffff;border-radius:8px;text-decoration:none;font-weight:600">Confirm your email</a></p>'
        f'<p style="font-size:14px;color:#556a7b">{escape(lasts)}</p>'
        f'<p style="font-size:14px;color:#556a7b">Button not working? Paste this into your browser:<br>{escape(link)}</p>'
        '<p style="font-size:14px;color:#556a7b">Didn&rsquo;t sign up? Ignore this email. No account is usable until the address is confirmed.</p>'
        "</div>"
    )
    return MailMessage(subject, text, html)


class Mailer(Protocol):
    name: str  # "resend", "smtp" or "off": only for the log
    configured: bool  # false: nothing can be sent, so the invite and sign-up endpoints answer 503 before they store anything

    def send(self, to: str, message: MailMessage) -> None:
        """Sends the message to one address, or raises MailError."""
        ...

    def send_invite(self, to: str, message: MailMessage) -> None:
        """Same as `send`; the name the invite code uses."""
        ...


class ResendMailer:
    def __init__(self, settings: Settings, client: httpx.Client | None = None):
        self.name = "resend"
        self._key = settings.resend_api_key
        self._from = settings.mail_from
        self._client = client or httpx.Client(timeout=TIMEOUT_S)
        # The link needs the site's address and the sender a verified domain: without all three the feature is off.
        self.configured = bool(self._key and self._from and settings.app_base_url)

    def send(self, to: str, message: MailMessage) -> None:
        if not self.configured:
            raise MailError("Email is not configured.")
        try:
            res = self._client.post(
                API,
                headers={"Authorization": f"Bearer {self._key}"},
                json={"from": self._from, "to": [to], "subject": message.subject, "html": message.html, "text": message.text},
            )
        except httpx.HTTPError as e:
            raise MailError(f"Resend could not be reached ({type(e).__name__}: {_safe(e, self._key)}).") from e
        if res.status_code >= 300:
            raise MailError(f"Resend refused the email: HTTP {res.status_code}{self._why(res, to)}")

    send_invite = send

    def _why(self, res: httpx.Response, to: str) -> str:
        """Resend's own reason (its error `name` and `message`), cut short and scrubbed. Never the request."""
        try:
            body = res.json()
            reason = f"{body.get('name', '')}: {body.get('message', '')}".strip(": ")
        except (ValueError, AttributeError):
            reason = ""
        return f" - {_safe(reason, self._key, to)}" if reason else ""


class SmtpMailer:
    """Any SMTP server (Gmail with an app password works). The password stays on the server and is never logged."""

    def __init__(self, settings: Settings, connect=None):
        self.name = "smtp"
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

    def send(self, to: str, message: MailMessage) -> None:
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
            raise MailError(f"SMTP server {self._host}:{self._port} refused or could not be reached: {self._why(e, to)}") from e

    send_invite = send

    def _why(self, e: Exception, to: str) -> str:
        """The kind of failure and the server's own words, scrubbed of the password, the login and the recipient."""
        if isinstance(e, smtplib.SMTPResponseException):
            reply = e.smtp_error.decode(errors="replace") if isinstance(e.smtp_error, bytes) else e.smtp_error
            return f"{type(e).__name__} {e.smtp_code} {_safe(reply, self._password, self._user, to)}"
        return f"{type(e).__name__} {_safe(e, self._password, self._user, to)}".strip()


class NullMailer:
    """Used when email is not configured."""

    configured = False
    name = "off"

    def send(self, to: str, message: MailMessage) -> None:
        raise MailError("Email is not configured.")

    send_invite = send


def _missing(settings: Settings, names: dict[str, str]) -> str:
    return ", ".join(env for env, field in names.items() if not getattr(settings, field))


def describe_mail(settings: Settings) -> None:
    """One log line at startup that says which provider sends email, or exactly which settings are missing.
    Setting NAMES only, never a value."""
    resend = ResendMailer(settings)
    smtp = SmtpMailer(settings)
    if resend.configured and smtp.configured:
        log.warning("Email: using RESEND. The SMTP_* settings are ignored while RESEND_API_KEY is set; empty it to use SMTP.")
    elif resend.configured:
        log.warning("Email: using RESEND (sender domain must be verified in Resend).")
    elif smtp.configured:
        log.warning("Email: using SMTP via %s:%s.", settings.smtp_host, settings.smtp_port)
    else:
        log.warning(
            "Email is OFF (invites and password sign-up are unavailable). Resend is missing: %s. SMTP is missing: %s.",
            _missing(settings, {"RESEND_API_KEY": "resend_api_key", "MAIL_FROM": "mail_from", "APP_BASE_URL": "app_base_url"}) or "nothing",
            _missing(settings, {"SMTP_HOST": "smtp_host", "SMTP_USER": "smtp_user", "SMTP_PASSWORD": "smtp_password", "APP_BASE_URL": "app_base_url"}) or "nothing",
        )


@lru_cache
def get_mailer() -> Mailer:
    """FastAPI dependency; tests override it with a fake. Cached, so change the settings and clear get_settings AND this."""
    settings = get_settings()
    for mailer in (ResendMailer(settings), SmtpMailer(settings)):
        if mailer.configured:
            return mailer
    return NullMailer()
