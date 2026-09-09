#!/usr/bin/env bash
# Launch the pool locally and expose it on a public HTTPS link.
#
#   ./run.sh            local + public tunnel link (for texting out)
#   ./run.sh --local    local only, no tunnel
#
# Ctrl+C stops everything. The tunnel URL changes every run, so re-send the
# link if you restart.

set -euo pipefail
cd "$(dirname "$0")"

PORT="${PORT:-8090}"
TUNNEL=1
[ "${1:-}" = "--local" ] && TUNNEL=0

if [ ! -f .env ]; then
  echo "error: no .env file. DATABASE_URL must point at Supabase." >&2
  exit 1
fi
if ! grep -q '^DATABASE_URL=postgres' .env; then
  echo "warning: DATABASE_URL is not set to Postgres in .env." >&2
  echo "         The app will fall back to a local SQLite file, so picks" >&2
  echo "         will NOT be shared with anyone else." >&2
  read -r -p "         Continue anyway? [y/N] " reply
  [ "$reply" = "y" ] || exit 1
fi

if lsof -nP -iTCP:"$PORT" -sTCP:LISTEN >/dev/null 2>&1; then
  echo "error: port $PORT is already in use." >&2
  echo >&2
  lsof -nP -iTCP:"$PORT" -sTCP:LISTEN 2>/dev/null | sed 's/^/       /' >&2
  echo >&2
  echo "       Something is already serving there -- probably an earlier run." >&2
  echo "       Stop it, then try again:" >&2
  echo >&2
  echo "         pkill -f 'uvicorn app.main:app'; pkill -f 'cloudflared tunnel'" >&2
  echo >&2
  echo "       Or use a different port:  PORT=8091 ./run.sh" >&2
  exit 1
fi

cleanup() {
  # Clear the trap first so this cannot re-enter via EXIT after INT.
  trap - EXIT INT TERM
  echo
  echo "shutting down..."
  for pid in ${TUNNEL_PID:-} ${APP_PID:-}; do
    kill "$pid" 2>/dev/null || true
  done
  # Ctrl+C in a terminal signals the whole foreground group, but a signal sent
  # to just this script would otherwise leave a server holding the port.
  sleep 1
  for pid in ${TUNNEL_PID:-} ${APP_PID:-}; do
    kill -9 "$pid" 2>/dev/null || true
  done
}
trap cleanup EXIT INT TERM

echo "starting the pool on port $PORT..."
python3 -m uvicorn app.main:app --host 127.0.0.1 --port "$PORT" --log-level warning &
APP_PID=$!

for _ in $(seq 1 25); do
  if ! kill -0 "$APP_PID" 2>/dev/null; then
    echo "error: the app exited during startup. Output above should say why." >&2
    exit 1
  fi
  if curl -fsS -m 2 "http://127.0.0.1:$PORT/api/health" >/dev/null 2>&1; then
    break
  fi
  sleep 1
done
if ! curl -fsS -m 3 "http://127.0.0.1:$PORT/api/health" >/dev/null 2>&1; then
  echo "error: the app did not come up. Check the output above." >&2
  exit 1
fi
echo "  database: $(curl -fsS -m 10 "http://127.0.0.1:$PORT/api/health")"

if [ "$TUNNEL" = "0" ]; then
  echo
  echo "  On this Mac:  http://127.0.0.1:$PORT"
  echo "  Straight in:  http://127.0.0.1:$PORT/?me=jarrett"
  echo
  echo "Ctrl+C to stop."
  wait "$APP_PID"
  exit 0
fi

if ! command -v cloudflared >/dev/null 2>&1; then
  echo "error: cloudflared not installed. Use ./run.sh --local, or" >&2
  echo "       brew install cloudflared" >&2
  exit 1
fi

LOG="$(mktemp -t officepool-tunnel)"
echo "opening the public tunnel..."
cloudflared tunnel --url "http://127.0.0.1:$PORT" >"$LOG" 2>&1 &
TUNNEL_PID=$!

# The `|| true` is required. Under `set -e` with pipefail, grep finding
# nothing makes the pipeline return 1, the assignment inherits that status, and
# the script exits -- which it always did on the first poll, before the tunnel
# had printed its URL.
URL=""
for _ in $(seq 1 40); do
  URL="$(grep -oE 'https://[a-z0-9-]+\.trycloudflare\.com' "$LOG" 2>/dev/null | head -1 || true)"
  [ -n "$URL" ] && break
  sleep 1
done
if [ -z "$URL" ]; then
  echo "error: no tunnel URL appeared. Tunnel log:" >&2
  tail -20 "$LOG" >&2
  exit 1
fi

cat <<EOF

  ────────────────────────────────────────────────────────────
   Text these out:

     Dad      $URL/?me=dad
     Connor   $URL/?me=connor
     You      $URL/?me=jarrett

   Admin (enter winners):
     $URL/admin?k=$(grep '^ADMIN_KEY=' .env | cut -d= -f2-)

   On this Mac: http://127.0.0.1:$PORT
  ────────────────────────────────────────────────────────────

  Keep this window open and the Mac awake. Ctrl+C stops it.
  The link changes each restart.

EOF

wait "$TUNNEL_PID"
