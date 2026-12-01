# english-tutor-be

FastAPI backend for Daily Word (the `english-tutor` frontend). It owns all game logic and player progress: the daily
word (rolls over at midnight Nepal time, UTC+5:45), practice words, guess scoring, hints, XP, streaks, levels, badges,
saved games, dictionary entries and the ElevenLabs speech fallback. The answer never leaves the backend before a game
ends. Players have accounts: email and password, or Google sign-in. A session is two HttpOnly cookies (a 15-minute
access JWT and a 30-day rotating refresh token), so the browser must reach this API through the frontend's own origin.

## Run it

Needs Python 3.12, [uv](https://docs.astral.sh/uv/) and Docker (for Postgres).

```bash
cp .env.example .env              # set JWT_SECRET (required); COOKIE_SECURE=false for plain-http local use
docker compose up -d db           # Postgres on localhost:5434; also creates the english_tutor_test database
uv sync
uv run alembic upgrade head       # create the tables (the Docker image does not run this for you)
uv run uvicorn app.main:create_app --factory --reload   # http://localhost:8000
```

Point the frontend at it with `BACKEND_URL=http://localhost:8000` in `english-tutor/.env.local`.

## Deploy it (for DevOps)

The backend is a container (`Dockerfile`) that needs a Postgres 17 database and the environment variables below. It
serves plain HTTP on port 8000 and has to sit behind HTTPS, because the session cookies are `Secure`.

| Variable | Required | What it is |
|---|---|---|
| `DATABASE_URL` | yes | `postgresql+psycopg://user:password@host:5432/dbname` |
| `JWT_SECRET` | yes | 32+ random characters, different per environment. The app refuses to start without it. Changing it signs everyone out. |
| `COOKIE_SECURE` | yes in production | `true` (the default). `false` only for plain-http local development. |
| `TRUSTED_PROXY_HOPS` | yes in production | How many proxies in front of this service append the visitor's address to `X-Forwarded-For` (a load balancer counts, the Next.js frontend does not). Usually `1`. `0` puts all visitors in one rate-limit bucket. |
| `GOOGLE_CLIENT_ID` | for Google sign-in | Google OAuth web client id, the same value as the frontend's `NEXT_PUBLIC_GOOGLE_CLIENT_ID`. Empty turns Google sign-in off (email sign-in still works). No client secret is used. |
| `ACCESS_TOKEN_TTL_SECONDS` | no | Default `900`. |
| `REFRESH_TOKEN_TTL_DAYS` | no | Default `30`. |
| `ELEVENLABS_API_KEY` | no | Only for the speech fallback when a clip is missing from the frontend's `public/audio`. Empty: those words just have no audio. |
| `AUDIO_ENABLED` | no | The audio switch. `false` (also `0`, `no`, `off`, any case) makes `GET /api/speech` answer 503 and ElevenLabs is never called. Unset or blank means on. `.env.example` ships it as `false`, which is not the default: delete the line or set `true` to turn audio on. The frontend has its own switch. |

Rollout, in this order:

1. **Migrate the database** from this image or checkout: `alembic upgrade head`. The image does not do it for you. Run it
   before the new backend starts, and before the frontend release.
   - `0002` (accounts) **deletes all existing anonymous players** with their games, learned words and badges. It was agreed
     that no environment holds data worth keeping. Take a backup first if you are unsure.
   - `0003` adds the nullable `users.picture` column.
2. **Start the backend.** Keep `--no-proxy-headers` (the Dockerfile's command has it); without it a caller can fake their
   address and dodge the rate limits.
3. **Release the frontend** (see `english-tutor/README.md`), with `BACKEND_URL` pointing at this service.

The browser never calls this service directly: the frontend's Next.js server forwards `/api/*` to it. Expose port 8000 to
the frontend only. Health check: `GET /api/health` (no session needed).

## Test it

```bash
uv run pytest
```

The tests use a real Postgres. `TEST_DATABASE_URL` must point at a database whose name ends in `_test`: the suite
truncates every table and refuses to run otherwise.

## API

| Endpoint | Purpose |
|---|---|
| `POST /api/auth/signup`, `/login`, `/google`, `/refresh`, `/logout`, `/logout-all` | Accounts and sessions (cookies). Rate-limited per address and per email. |
| `GET /api/me` | The signed-in user (with `picture`), stats, level, live streak, next daily time, which game to resume. 401 when signed out. |
| `POST /api/games {mode, remember?}` | Start or resume a daily or practice game. |
| `POST /api/games/{id}/guesses {guess}` | Score a guess; the guess that ends the game also returns `result`. |
| `POST /api/games/{id}/hints` | Buy a hint. |
| `GET /api/words/{word}` | Dictionary entry for a word the player has learned. |
| `GET /api/speech?word&clip` | ElevenLabs MP3 fallback (list words only). |

Every game endpoint needs a session. Errors are `{error, message}` with 400 `bad-request`, 401 `unauthorized`, 403
`forbidden`, 404 `unknown-puzzle`, 409 `email-taken`, 422 `not-a-word`, 429 `rate-limited`, 503 `not-configured`.
`tests/contract/` holds JSON fixtures of the wire shapes; copy them to `english-tutor/test/fixtures/` when they change.

## Pronunciation clips

```bash
uv run python -m scripts.generate_audio            # only missing clips, into ../english-tutor/public/audio
uv run python -m scripts.generate_audio --force    # all of them again
```

Commit the frontend's `public/audio` afterwards. See the script's docstring for more options.

## Layout

```
app/api/        routers and the signed-in-user dependency
app/services/   auth, Google ID-token check, tokens, rate limits, game, player, words and speech
app/domain/     pure rules, progression, clock (no DB or HTTP)
app/db/         SQLAlchemy models and session
app/data/       words.json and dictionary.txt
alembic/        migrations
scripts/        generate_audio.py
tests/          domain, services, api, contract
```
