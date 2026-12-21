"""Sign up, sign in, refresh and sign out.

Tokens travel only in HttpOnly cookies, never in a response body, so frontend JavaScript cannot read them.
Handlers stay thin: input checks, one `auth_service` call, cookies. Each commits before it answers, so a client
is never handed a cookie for a session that did not get saved.
"""
import logging

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.api.cookies import REFRESH_COOKIE, clear_session_cookies, set_session_cookies
from app.api.deps import client_ip, current_user, get_now, require_same_origin
from app.db.models import User
from app.db.session import get_session
from app.schemas import AuthOut, GoogleIn, LoginIn, OkOut, ResendIn, SignupIn, UserOut, VerificationPendingOut, VerifyEmailIn
from app.services import auth_service
from app.services.auth_service import AuthResult
from app.services.errors import STATUS, GameError
from app.services.mailer import Mailer, get_mailer
from app.services.google_identity import IdTokenUnavailable, IdTokenVerifier, NotConfigured, get_id_token_verifier

log = logging.getLogger("english_tutor")

router = APIRouter(prefix="/api/auth", dependencies=[Depends(require_same_origin)])


def _user_agent(request: Request) -> str | None:
    return request.headers.get("user-agent")


def _signed_in(response: Response, result: AuthResult) -> AuthOut:
    set_session_cookies(response, result.access_token, result.refresh_token)
    return AuthOut(user=UserOut.model_validate(result.user))


def _error(code: str, message: str, status: int) -> JSONResponse:
    return JSONResponse({"error": code, "message": message}, status_code=status)


@router.post("/signup", response_model=VerificationPendingOut)
def signup(
    body: SignupIn,
    request: Request,
    session: Session = Depends(get_session),
    now=Depends(get_now),
    mailer: Mailer = Depends(get_mailer),
):
    """No cookies: the account starts a session only when its emailed link is opened (`/verify-email`)."""
    email, password, name = auth_service.check_signup_input(body.email, body.password, body.name, body.accepted_terms)
    result = auth_service.signup(session, now, mailer=mailer, email=email, password=password, name=name, ip=client_ip(request))
    session.commit()
    return VerificationPendingOut(verification_required=True, email=result.email)


@router.post("/verify-email", response_model=AuthOut)
def verify_email(
    body: VerifyEmailIn,
    request: Request,
    response: Response,
    session: Session = Depends(get_session),
    now=Depends(get_now),
):
    token = auth_service.check_verify_input(body.token)
    result = auth_service.verify_email(session, now, raw_token=token, ip=client_ip(request), user_agent=_user_agent(request))
    out = _signed_in(response, result)
    session.commit()
    return out


@router.post("/resend-verification", response_model=OkOut)
def resend_verification(
    body: ResendIn,
    request: Request,
    session: Session = Depends(get_session),
    now=Depends(get_now),
    mailer: Mailer = Depends(get_mailer),
):
    """Always the same answer, whether or not the address has an unverified account."""
    email = auth_service.check_resend_input(body.email)
    auth_service.resend_verification(session, now, mailer=mailer, email=email, ip=client_ip(request))
    session.commit()
    return OkOut(ok=True)


@router.post("/login", response_model=AuthOut)
def login(
    body: LoginIn,
    request: Request,
    response: Response,
    session: Session = Depends(get_session),
    now=Depends(get_now),
    mailer: Mailer = Depends(get_mailer),
):
    email, password = auth_service.check_login_input(body.email, body.password)
    result = auth_service.login(
        session, now, mailer=mailer, email=email, password=password, ip=client_ip(request), user_agent=_user_agent(request)
    )
    out = _signed_in(response, result)
    session.commit()
    return out


@router.post("/google", response_model=AuthOut)
def google(
    body: GoogleIn,
    request: Request,
    response: Response,
    session: Session = Depends(get_session),
    now=Depends(get_now),
    verifier: IdTokenVerifier = Depends(get_id_token_verifier),
):
    credential = auth_service.check_google_input(body.credential)
    try:
        result = auth_service.google_sign_in(
            session, now, verifier=verifier, credential=credential, ip=client_ip(request), user_agent=_user_agent(request)
        )
    except NotConfigured:
        return _error("not-configured", "Google sign-in is not set up.", 503)
    except IdTokenUnavailable:
        log.warning("Google sign-in could not be checked: Google's keys were unreachable.")
        return _error("upstream", "Google could not be reached. Try again in a moment.", 502)
    out = _signed_in(response, result)
    session.commit()
    return out


@router.post("/refresh", response_model=AuthOut)
def refresh(
    request: Request,
    response: Response,
    session: Session = Depends(get_session),
    now=Depends(get_now),
):
    try:
        result = auth_service.refresh(
            session, now, raw_token=request.cookies.get(REFRESH_COOKIE) or "", user_agent=_user_agent(request)
        )
    except GameError as e:
        if e.code != "unauthorized":
            raise
        # The session is over: say so, and drop the cookies so the browser stops sending them.
        refused = _error(e.code, e.message, STATUS[e.code])
        clear_session_cookies(refused)
        return refused
    out = _signed_in(response, result)  # a replay inside the grace window renews only the access cookie
    session.commit()
    return out


@router.post("/logout", response_model=OkOut)
def logout(
    request: Request,
    response: Response,
    session: Session = Depends(get_session),
    now=Depends(get_now),
):
    """Always succeeds: signed out is signed out, whether or not there was a session to end."""
    auth_service.logout(session, now, raw_token=request.cookies.get(REFRESH_COOKIE) or "")
    clear_session_cookies(response)
    session.commit()
    return OkOut(ok=True)


@router.post("/logout-all", response_model=OkOut)
def logout_all(
    response: Response,
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
    now=Depends(get_now),
):
    auth_service.logout_all(session, now, user_id=user.id)
    clear_session_cookies(response)
    session.commit()
    return OkOut(ok=True)
