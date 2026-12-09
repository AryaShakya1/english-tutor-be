#!/usr/bin/env bash
# The only thing the pipeline's SSH key may run on the Droplet. Install it OUTSIDE the checkouts, for example
# /var/www/english_tutor/deploy-entry.sh, and tie the key to it in ~/.ssh/authorized_keys:
#
#   command="/var/www/english_tutor/deploy-entry.sh",no-port-forwarding,no-agent-forwarding,no-pty,no-X11-forwarding ssh-ed25519 AAAA... github-deploy
#
# GitHub Actions runs `ssh <host> english-tutor-be` (or `english-tutor`); sshd passes that word in
# SSH_ORIGINAL_COMMAND. Anything else is refused. The word is never executed or interpolated into a command.
# Copy this file again by hand when it changes: it does not update itself.
set -euo pipefail

ROOT="${DEPLOY_ROOT:-/var/www/english_tutor}"
LOCK_FILE="${DEPLOY_LOCK:-$ROOT/.deploy.lock}"
LOCK_WAIT_SECONDS=900

repo="${SSH_ORIGINAL_COMMAND:-${1:-}}"
case "$repo" in
  english-tutor-be) dir="${BACKEND_DIR:-$ROOT/english-tutor-be}" ;;
  english-tutor) dir="${FRONTEND_DIR:-$ROOT/english-tutor}" ;;
  *)
    echo "refused: unknown deploy target" >&2
    exit 2
    ;;
esac

command -v flock >/dev/null 2>&1 || {
  echo "flock is not installed" >&2
  exit 1
}
exec 9>"$LOCK_FILE"
flock -w "$LOCK_WAIT_SECONDS" 9 || {
  echo "another deploy is still running" >&2
  exit 1
}

export GIT_TERMINAL_PROMPT=0
cd "$dir"
branch="$(git rev-parse --abbrev-ref HEAD)"
[ "$branch" = "main" ] || {
  echo "refused: $dir is on '$branch', not main" >&2
  exit 1
}

echo "==> git pull --ff-only origin main ($repo)"
git pull --ff-only origin main
exec bash deploy/deploy.sh
