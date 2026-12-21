# english-tutor-be

FastAPI backend for Cluelly (the `english-tutor` frontend). It owns all game logic and player progress: the daily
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
| `RESEND_API_KEY` | for password sign-up and email invites | A Resend API key with Sending access. Empty (and no `SMTP_*`) turns email off: password sign-up cannot send its confirmation link and answers 503 `email-unavailable` (Google sign-in still works), the invite endpoint answers 503 too, and the 3-minute join codes still work. Server environment only, never in git. See [Email invites with Resend](#email-invites-with-resend). |
| `MAIL_FROM` | for password sign-up and email invites | The sender, e.g. `Cluelly <invites@mail.your-domain.com>`. Its domain must show Verified in Resend. Empty turns email off when Resend is the provider. |
| `APP_BASE_URL` | for password sign-up and email invites | The public address of the website people open (the frontend), no trailing slash, e.g. `https://www.your-domain.com`. Links are `<APP_BASE_URL>/invite/<token>` and `<APP_BASE_URL>/verify-email/<token>`. Not the backend address. Empty turns email off. |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD` | no | Send email (confirmation links and invites) through any SMTP server instead of Resend. Ignored while `RESEND_API_KEY` is set. |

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

### Single Droplet (Docker Compose)

`docker-compose.prod.yml` runs this service and its Postgres on one host. Use it instead of `docker-compose.yml`, which
publishes Postgres on a host port with a well-known password (Docker's published ports bypass `ufw`). Here Postgres has no
published port, and the API listens on `127.0.0.1:8000` only, for a frontend on the same host.

In `.env` (copy `.env.example`), on top of the table above:

- `POSTGRES_PASSWORD`: a strong password, letters and digits only (a `$` is interpolated by compose and a `@` or `/`
  breaks the URL). Compose refuses to start without it. Postgres applies it only when the `pgdata` volume is first
  created, so changing it later does not change the database's password.
- `DATABASE_URL=postgresql+psycopg://english_tutor:<POSTGRES_PASSWORD>@db:5432/english_tutor`: host `db` and the same
  password.
- `COOKIE_SECURE=true` and `TRUSTED_PROXY_HOPS=1` (one proxy such as Caddy in front of Next.js).

First deploy:

```bash
docker compose -f docker-compose.prod.yml up -d db
docker compose -f docker-compose.prod.yml build api
docker compose -f docker-compose.prod.yml run --rm api alembic upgrade head   # never automatic
docker compose -f docker-compose.prod.yml up -d api
curl http://127.0.0.1:8000/api/health
```

Update: `git pull`, then repeat the last three `docker compose` commands (build, migrate, up). Release the backend before
the frontend.

Backups: the data lives in the `pgdata` volume. Turn on the Droplet's backups, and take a dump before a migration:
`docker compose -f docker-compose.prod.yml exec -T db pg_dump -U english_tutor english_tutor > ~/backups/english_tutor-$(date +%F).sql`
(create `~/backups` first). Keep dumps outside this checkout: the checkout is the Docker build context, so a dump left
here would be copied into the next image. Run compose from a directory with the same name each time (the `pgdata` volume
is named after it), and never run `down -v` in production: it deletes the database.

### Continuous deployment (GitHub Actions to the Droplet)

`.github/workflows/ci.yml` has two jobs. `test` runs `pytest` on every pull request to `main` (and again on each push to
`main`). `deploy` runs only for a push to `main`, only after `test` passes, and not when the push changes only `*.md` or
`docs/`. It SSHes into the Droplet with a key that can run nothing but `deploy/deploy-entry.sh`, which pulls `main` and
runs `deploy/deploy.sh`: back up the database to `~/backups` (newest 5 kept), build the image, `alembic upgrade head`,
restart the api, wait for `/api/health`. A failed build or migration stops the deploy and the old api keeps running.
`deploy.sh` only touches this checkout's compose project, so other apps on the server are left alone. The frontend
repository's workflow uses the same entry script and key (it runs `ssh … english-tutor`), so this setup is done once for
both.

One-time setup. Do it before the first merge, or the first `deploy` run fails on a missing secret (and changes nothing).

1. On the Droplet, as the user that owns the checkouts and pm2 (the deploy user): copy `deploy/deploy-entry.sh` to
   `/var/www/english_tutor/deploy-entry.sh` (outside the checkouts) and `chmod 755` it. Copy it again whenever it changes.
   It expects the checkouts at `/var/www/english_tutor/english-tutor-be` and `.../english-tutor`, both on `main`, with a
   `git pull` that works without a prompt. For other folders, prefix the command in step 3 with
   `BACKEND_DIR=/path ` (and `FRONTEND_DIR=/path `). The compose project is named after the backend folder, so it must be
   the folder the running containers came from.
2. `mkdir -p ~/backups`.
3. On your own machine, make a key used only for this: `ssh-keygen -t ed25519 -N "" -C github-deploy -f ~/.ssh/english_tutor_deploy`.
   Add the public half to `~/.ssh/authorized_keys` on the Droplet as one line, so it can run only the entry script:

   ```
   command="/var/www/english_tutor/deploy-entry.sh",no-port-forwarding,no-agent-forwarding,no-pty,no-X11-forwarding ssh-ed25519 AAAA... github-deploy
   ```

4. Get the Droplet's host key and check its fingerprint against the server before trusting it: `ssh-keyscan -t ed25519 <droplet-ip>`
   on your machine, and `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` on the Droplet. The two must match.
5. In this repository's Settings, Secrets and variables, Actions, add four repository secrets: `DEPLOY_HOST` (the Droplet's
   address), `DEPLOY_USER` (that user), `DEPLOY_SSH_KEY` (the private key file's contents) and `DEPLOY_KNOWN_HOSTS` (the
   `ssh-keyscan` line from step 4). The frontend repository needs the same four.
6. Check the key: `ssh -i ~/.ssh/english_tutor_deploy <deploy-user>@<droplet-ip> english-tutor-be` runs a deploy, and the same
   command with any other word (for example `id`) is refused.

PATH: a forced command runs in a non-interactive shell, which does not read `~/.bashrc`. If `docker`, `node`, `npm` or
`pm2` come from nvm or a user prefix, put them on the path inside the `command=` string, for example
`command="PATH=/home/<deploy-user>/.nvm/versions/node/<version>/bin:/usr/local/bin:/usr/bin:/bin /var/www/english_tutor/deploy-entry.sh"`.
The deploy scripts stop with a clear message when `pm2`, `npm` or `curl` is missing.

Frontend prerequisites (the first frontend deploy is manual; the pipeline only updates it afterwards): in the `english-tutor`
checkout create `.env.local` (`BACKEND_URL=http://127.0.0.1:8000`, plus `NEXT_PUBLIC_*` as needed; both are fixed at build
time), run `npm ci && npm run build`, start it once with `pm2 start "npm start -- -H 127.0.0.1 -p 3100" --name frontend`
and run `pm2 save`. The deploy script then stops, rebuilds and restarts only the pm2 entry named `frontend`, which is
down while it builds; if `npm ci` or the build breaks the files it serves, the restart will crash-loop until the next
good deploy.

The server pulls whatever `main` is at that moment, not the exact commit that passed `test`. If two merges land close
together, the first deploy can ship the second commit before its tests finish. A fix that passes the tested commit to the
entry script is possible; until then, keep `main` protected so only reviewed, tested pull requests reach it.

Protect `main` (a repository admin does this once, in Settings, Rules, Rulesets): require a pull request before merging,
require the status check `test`, block force pushes, restrict deletions. Without it a direct push to `main` would deploy.
GitHub does not offer rulesets on a private repository of a free personal account, so `english-tutor` (private) cannot be
protected that way: its `deploy` job therefore runs only for commits that came from a merged pull request, and a direct
push never deploys.

Rolling back: revert the pull request on `main`; the revert deploys the previous code. Migrations are not reversed.
The dumps in `~/backups` are plain SQL from `pg_dump`.

## Email invites with Resend

A team creator can invite someone by email. The person gets a link, `<APP_BASE_URL>/invite/<token>`, that works for
3 days and once. The code is already in place; it stays off until the steps below are done. While it is off, the invite
endpoint answers 503 `email-unavailable` and the 3-minute join codes keep working. Below, `your-domain.com` is the domain
you bought. Send from a subdomain (`mail.your-domain.com`): its DNS records stay separate from your website and any other
mail on the root domain.

1. **Create a Resend account** at [resend.com](https://resend.com).
2. **Add the sending domain.** In Resend, Domains, Add Domain, enter `mail.your-domain.com`. Pick the region closest to
   your players.
3. **Add the DNS records at your domain registrar.** Resend lists them on the domain's Records tab: a DKIM `TXT`
   record (name starts with `resend._domainkey`) and the SPF records (an `MX` and a `TXT` on a `send` name). Copy them
   exactly as shown. Your registrar may want the name without the domain part, or with it; if it appends the domain
   itself, do not repeat it. A `CNAME` record must not be proxied (on Cloudflare, set it to "DNS only", the grey cloud).
   Optional but recommended: a `_dmarc` `TXT` record, for example `v=DMARC1; p=none;`, so mailbox providers can see your policy.
4. **Verify.** Click Verify DNS Records. The status goes from Pending to **Verified**, usually within minutes, sometimes
   hours. Resend gives up after 72 hours (Failed): fix the records and verify again. Sending from a domain that is not
   verified yet is refused with a 403, so wait for Verified before step 8.
5. **Create an API key.** Resend, API Keys, Create API Key, permission **Sending access** (it can only send email), and
   optionally restrict it to the `mail.your-domain.com` domain. Copy it now; Resend shows it once.
6. **Set the three variables** in the environment of the backend (on the Droplet: the `.env` that
   `docker-compose.prod.yml` reads; locally: your gitignored `.env`):

   ```
   RESEND_API_KEY=<the key from step 5>
   MAIL_FROM="Cluelly <invites@mail.your-domain.com>"
   APP_BASE_URL=https://www.your-domain.com
   ```

   `APP_BASE_URL` is the address of the website, not of this API. Quote `MAIL_FROM`: it contains spaces and `<>`. The key
   goes only in the server's environment. Never put it in git, in `.env.example`, or in the frontend.
7. **Apply it.** A variable change needs no migration, only a restart of the api. On the Droplet:

   ```bash
   docker compose -f docker-compose.prod.yml up -d api
   curl http://127.0.0.1:8000/api/health
   docker compose -f docker-compose.prod.yml logs api | grep "Invite email"
   ```

   The log line must say `Invite email: using RESEND`. If it says `Invite email is OFF`, it lists the missing variable
   names (never their values). If you also set `SMTP_*`, Resend wins while `RESEND_API_KEY` is set. A merge to `main` that
   changes only `*.md` or `docs/` does not deploy, so this step is manual.
8. **Send a test email** before inviting anyone. On the Droplet, from the checkout (the image must contain the script,
   so run it only after the deploy that includes it has built the image; `up -d api` alone does not rebuild):

   ```bash
   docker compose -f docker-compose.prod.yml run --rm api python -m scripts.send_test_invite you@example.com
   ```

   On your own machine, use a disposable environment so the live `.venv` is not touched
   (`UV_PROJECT_ENVIRONMENT` points at a scratch directory):

   ```bash
   UV_PROJECT_ENVIRONMENT=/tmp/resend-check uv run python -m scripts.send_test_invite you@example.com
   ```

   It sends one email with the real settings, from `.env` or the environment, to the address you type, and prints which
   provider sent it. The link inside is a dummy. It makes no invite and never touches the database, but the email is
   real, so type only an address you own. Check the inbox and the spam folder.
9. **Try it for real.** In the app, create a team, invite a second address, open the link from that email while signed in
   with that address, and accept.

### If it does not work

| You see | Cause and fix |
|---|---|
| `Invite email is OFF` in the log, or 503 `email-unavailable` in the app | One of `RESEND_API_KEY`, `MAIL_FROM` or `APP_BASE_URL` is empty in the environment the api started with. The log line names which. Fix it, then `up -d api`. |
| `HTTP 403` from Resend (`validation_error`) | The `MAIL_FROM` domain is not verified, or it is not the domain you verified (`mail.your-domain.com`, not `your-domain.com`). Check the status on Resend's Domains page. |
| `HTTP 401` from Resend | The key is wrong, was deleted, or has a stray space or quote. Create a new key and update `.env`. |
| `HTTP 422` from Resend | `MAIL_FROM` is not a valid sender. Use `Name <address@domain>` and quote it in `.env`. |
| `HTTP 429` from Resend | Too many sends at once (the default limit is 10 requests a second). Wait and try again. |
| 502 `email-failed` in the app | Resend refused or could not be reached. The invite was cancelled so no dead link stays live. The api log has the reason, scrubbed of the key and the address. Fix the cause and invite again. |
| The email arrives in spam | Check the domain is Verified, add the DMARC record from step 3, and send a few real invites; new domains build a reputation slowly. |
| The link opens the wrong site | `APP_BASE_URL` points at the wrong place. It must be the website, with `https://` and no trailing slash. |

### Rotating the key

If the key may have leaked: create a new key in Resend (Sending access, same domain), put it in the server's `.env`,
run `docker compose -f docker-compose.prod.yml up -d api`, send a test email (step 8), then delete the old key in
Resend. Rotating loses nothing: invites already sent stay valid, because the link holds its own token, not the key.

## Test it

```bash
uv run pytest
```

The tests use a real Postgres. `TEST_DATABASE_URL` must point at a database whose name ends in `_test`: the suite
truncates every table and refuses to run otherwise.

## API

| Endpoint | Purpose |
|---|---|
| `POST /api/auth/signup`, `/login`, `/google`, `/refresh`, `/logout`, `/logout-all` | Accounts and sessions (cookies). Rate-limited per address and per email. `signup` needs `acceptedTerms: true` (the Terms checkbox); it is recorded on the user. |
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
