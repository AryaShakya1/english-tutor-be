"""App factory: routers, error envelope, injectable clock."""
import logging
from collections.abc import Callable
from datetime import UTC, datetime

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.api import admin, auth, crossword, expressions, games, hunt, invites, me, rankings, speech, teams, where, words, world
from app.config import get_settings
from app.services.errors import STATUS, GameError
from app.services.mailer import describe_mail

log = logging.getLogger("english_tutor")


def error_body(code: str, message: str) -> dict[str, str]:
    return {"error": code, "message": message}


def create_app(now: Callable[[], datetime] | None = None) -> FastAPI:
    """`now` is injectable so tests can freeze the clock (Nepal-midnight rollover)."""
    secret = get_settings().jwt_secret.strip()
    if len(secret) < 32:
        raise RuntimeError(
            "JWT_SECRET is not set or is shorter than 32 characters. Put a long random value in .env (see .env.example) before starting."
        )
    describe_mail(get_settings())
    app = FastAPI(title="Cluelly API")
    app.state.now = now or (lambda: datetime.now(UTC))

    @app.middleware("http")
    async def no_store(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("Cache-Control", "no-store")
        return response

    @app.exception_handler(GameError)
    async def game_error(request: Request, exc: GameError):
        if exc.code in ("unauthorized", "forbidden", "rate-limited"):
            # What was refused and why, never the credentials: no body, header or cookie value is logged.
            # The route's template, not the URL: /api/invites/{token} must not put a live secret in the log.
            route = request.scope.get("route")
            log.info("Refused %s %s: %s", request.method, getattr(route, "path", request.url.path), exc.code)
        return JSONResponse(error_body(exc.code, exc.message), status_code=STATUS[exc.code])

    @app.exception_handler(RequestValidationError)
    async def bad_request(_: Request, exc: RequestValidationError):
        return JSONResponse(error_body("bad-request", "Bad request."), status_code=400)

    @app.exception_handler(Exception)
    async def server_error(_: Request, exc: Exception):
        log.exception("Unexpected error in game API", exc_info=exc)
        return JSONResponse(error_body("server-error", "Something went wrong."), status_code=500)

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    app.include_router(auth.router)
    app.include_router(me.router)
    app.include_router(teams.router)
    app.include_router(rankings.router)
    app.include_router(invites.router)
    app.include_router(admin.router)
    app.include_router(games.router)
    app.include_router(words.router)
    app.include_router(crossword.router)
    app.include_router(expressions.router)
    app.include_router(world.router)
    app.include_router(where.router)
    app.include_router(hunt.router)
    app.include_router(speech.router)
    return app
