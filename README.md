# english-tutor-be

FastAPI backend for Daily Word (the `english-tutor` frontend). It owns all game logic and player progress: the daily
word (rolls over at midnight Nepal time, UTC+5:45), practice words, guess scoring, hints, XP, streaks, levels, badges,
saved games, dictionary entries and the ElevenLabs speech fallback. The answer never leaves the backend before a game
ends. There are no accounts yet: the browser sends an anonymous `X-Player-Id` (a UUID) with every request.

## Run it

Needs Python 3.12, [uv](https://docs.astral.sh/uv/) and Docker (for Postgres).

```bash
cp .env.example .env              # set ELEVENLABS_API_KEY if you want the speech fallback
docker compose up -d db           # Postgres on localhost:5434; also creates the english_tutor_test database
uv sync
uv run alembic upgrade head       # create the tables (the Docker image does not run this for you)
uv run uvicorn app.main:create_app --factory --reload   # http://localhost:8000
```

Point the frontend at it with `BACKEND_URL=http://localhost:8000` in `english-tutor/.env.local`.

## Test it

```bash
uv run pytest
```

The tests use a real Postgres. `TEST_DATABASE_URL` must point at a database whose name ends in `_test`: the suite
truncates every table and refuses to run otherwise.

## API

| Endpoint | Purpose |
|---|---|
| `GET /api/me` | Stats, level, live streak, next daily time, which game to resume. |
| `POST /api/games {mode, remember?}` | Start or resume a daily or practice game. |
| `POST /api/games/{id}/guesses {guess}` | Score a guess; the guess that ends the game also returns `result`. |
| `POST /api/games/{id}/hints` | Buy a hint. |
| `GET /api/words/{word}` | Dictionary entry for a word the player has learned. |
| `GET /api/speech?word&clip` | ElevenLabs MP3 fallback (list words only). |

Errors are `{error, message}` with 400 `bad-request`, 404 `unknown-puzzle`, 422 `not-a-word`.
`tests/contract/` holds JSON fixtures of the wire shapes; copy them to `english-tutor/test/fixtures/` when they change.

## Pronunciation clips

```bash
uv run python -m scripts.generate_audio            # only missing clips, into ../english-tutor/public/audio
uv run python -m scripts.generate_audio --force    # all of them again
```

Commit the frontend's `public/audio` afterwards. See the script's docstring for more options.

## Layout

```
app/api/        routers and the X-Player-Id dependency
app/services/   game, player, words and speech orchestration
app/domain/     pure rules, progression, clock (no DB or HTTP)
app/db/         SQLAlchemy models and session
app/data/       words.json and dictionary.txt
alembic/        migrations
scripts/        generate_audio.py
tests/          domain, services, api, contract
```
