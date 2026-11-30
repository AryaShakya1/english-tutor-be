"""App factory: routers, error envelope, injectable clock."""
import logging
from collections.abc import Callable
from datetime import UTC, datetime

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.api import games, me, speech, words
from app.services.errors import STATUS, GameError

log = logging.getLogger("english_tutor")


def error_body(code: str, message: str) -> dict[str, str]:
    return {"error": code, "message": message}


def create_app(now: Callable[[], datetime] | None = None) -> FastAPI:
    """`now` is injectable so tests can freeze the clock (Nepal-midnight rollover)."""
    app = FastAPI(title="Daily Word API")
    app.state.now = now or (lambda: datetime.now(UTC))

    @app.middleware("http")
    async def no_store(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("Cache-Control", "no-store")
        return response

    @app.exception_handler(GameError)
    async def game_error(_: Request, exc: GameError):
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

    app.include_router(me.router)
    app.include_router(games.router)
    app.include_router(words.router)
    app.include_router(speech.router)
    return app
