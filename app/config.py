from functools import lru_cache

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://english_tutor:english_tutor@localhost:5434/english_tutor"
    elevenlabs_api_key: str = ""
    elevenlabs_voice_id: str = ""
    elevenlabs_model_id: str = ""
    # false turns the pronunciation audio off: /api/speech answers 503 and ElevenLabs is never called. Unset means on.
    audio_enabled: bool = True

    # Auth. jwt_secret signs access tokens; the app refuses to start without it (see create_app).
    jwt_secret: str = ""
    # Empty on purpose until the Google OAuth client exists; Google sign-in then answers 503.
    google_client_id: str = ""
    access_token_ttl_seconds: int = 900
    refresh_token_ttl_days: int = 30
    # Cookies carry `Secure` unless this is false (plain-http local development).
    cookie_secure: bool = True
    # How many proxies in front of this app append the visitor's address to X-Forwarded-For: a load balancer or the
    # hosting platform's edge proxy counts; the Next.js server does NOT (its /api rewrite passes the header through
    # untouched, so with only Next in front the header is whatever the caller sent). 0 trusts nothing and uses the
    # socket address, so every visitor behind one frontend shares one rate-limit bucket: fine for local development,
    # too tight for production. Too high a number lets callers dodge the per-address limits with their own header.
    # Run uvicorn with --no-proxy-headers (the Dockerfile does): by default it rewrites the socket address from the
    # header whenever the peer is 127.0.0.1, which would make even 0 caller-controlled on a single host.
    trusted_proxy_hops: int = 0
    # Comma-separated emails that are super admins. The only way to become one: the role is synced when a session
    # starts or renews (listed -> super_admin, no longer listed -> user).
    super_admin_emails: str = ""
    # Email (team invites and the password sign-up confirmation link) goes out through Resend. Without a key, email invites and
    # password sign-up answer 503; join codes and Google sign-in keep working.
    resend_api_key: str = ""
    # The sender shown on invite emails, e.g. "Cluelly <invites@your-domain>"; the domain must be verified in Resend.
    mail_from: str = ""
    # Or send through any SMTP server instead (e.g. Gmail with an app password: smtp.gmail.com, your address, the app password).
    # Resend wins when both are set. MAIL_FROM defaults to SMTP_USER; Gmail only sends as the account that signed in.
    smtp_host: str = ""
    smtp_port: int = 587  # 587 starts TLS on the open connection; 465 is TLS from the start
    smtp_user: str = ""
    smtp_password: str = ""
    # The public origin of the website, no trailing slash: invite emails link to <app_base_url>/invite/<token>.
    app_base_url: str = ""

    @property
    def super_admin_set(self) -> frozenset[str]:
        return frozenset(e.strip().lower() for e in self.super_admin_emails.split(",") if e.strip())

    @field_validator("audio_enabled", mode="before")
    @classmethod
    def _blank_audio_flag_means_on(cls, value):
        """`AUDIO_ENABLED=` with nothing after it is the same as leaving the line out (on), not a startup crash."""
        return True if isinstance(value, str) and not value.strip() else value


@lru_cache
def get_settings() -> Settings:
    return Settings()
