#!/usr/bin/env bash
# Run the pool locally, for development.
#
#   ./run.sh            local only, on http://127.0.0.1:8090
#   ./run.sh --tunnel   also open a temporary public link
#
# THE LIVE POOL IS https://officepool.vercel.app -- permanent, always on, and
# what Dad and Connor should be using. You do not need this script for that.
#
# --tunnel exists only as a fallback if Vercel is ever down. Cloudflare quick
# tunnels get a random hostname per run, so any link you send dies the moment
# you restart, and Cloudflare throttles them after a handful in an hour.
#
# Ctrl+C stops everything.

set -euo pipefail
cd "$(dirname "$0")"

PORT="${PORT:-8090}"
TUNNEL=0
case "${1:-}" in
  --tunnel) TUNNEL=1 ;;
  --local|"") TUNNEL=0 ;;
  *) echo "usage: ./run.sh [--local|--tunnel]" >&2; exit 1 ;;
esac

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

port_busy() {
  lsof -nP -iTCP:"$1" -sTCP:LISTEN >/dev/null 2>&1
}

# A just-killed server can hold the socket for a moment, so give it a beat
# rather than failing on a race -- running pkill and this script back to back
# is the normal way to restart.
if port_busy "$PORT"; then
  printf "  port %s is busy, waiting for it to free" "$PORT"
  for _ in $(seq 1 8); do
    sleep 1
    printf "."
    port_busy "$PORT" || break
  done
  echo
fi

# Still busy? Take the next free port instead of stopping. The public tunnel
# URL is what gets shared, so which local port we land on does not matter.
if port_busy "$PORT"; then
  ORIGINAL_PORT="$PORT"
  for candidate in $(seq $((PORT + 1)) $((PORT + 20))); do
    if ! port_busy "$candidate"; then
      PORT="$candidate"
      break
    fi
  done
  if [ "$PORT" = "$ORIGINAL_PORT" ]; then
    echo "error: ports $ORIGINAL_PORT-$((ORIGINAL_PORT + 20)) are all in use." >&2
    exit 1
  fi
  echo "  port $ORIGINAL_PORT is still in use; using $PORT instead"
  echo "  (to clear the old one: pkill -f 'uvicorn app.main:app')"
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
  cat <<EOF

  ────────────────────────────────────────────────────────────
   Local development server

     http://127.0.0.1:$PORT/?me=jarrett

   The live pool everyone else uses is permanent:

     https://officepool.vercel.app

   Both read and write the same Supabase database, so picks made
   here show up there.
  ────────────────────────────────────────────────────────────

  Ctrl+C to stop.
EOF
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

# cloudflared prints the URL before the tunnel is usable -- its own banner says
# "it may take some time to be reachable", and the connection registers about a
# second later, with Cloudflare's edge taking longer still. Printing the link at
# that point hands out an address that answers "error 1033" until it catches up.
# So wait for registration, then poll the real URL until it actually serves.
printf "  waiting for the tunnel to register"
for _ in $(seq 1 30); do
  grep -q "Registered tunnel connection" "$LOG" 2>/dev/null && break
  printf "."
  sleep 1
done
echo

if grep -q "Registered tunnel connection" "$LOG" 2>/dev/null; then
  printf "  waiting for it to answer"
  READY=0
  for _ in $(seq 1 45); do
    if curl -fsS -o /dev/null -m 5 "$URL/api/health" 2>/dev/null; then
      READY=1
      break
    fi
    printf "."
    sleep 2
  done
  echo
  if [ "$READY" = "1" ]; then
    echo "  tunnel is live and answering"
  else
    echo "  warning: the tunnel registered but did not answer in 90s." >&2
    echo "           The link below may need another minute. If it shows" >&2
    echo "           \"error 1033\", wait and reload rather than restarting -- " >&2
    echo "           restarting changes the URL again." >&2
  fi
else
  echo "  warning: the tunnel never registered. Log:" >&2
  tail -10 "$LOG" >&2
fi

echo "$URL" > .tunnel-url

cat <<EOF

  ────────────────────────────────────────────────────────────
   Text these out:

     Dad      $URL/?me=dad
     Connor   $URL/?me=connor
     You      $URL/?me=jarrett

   Admin (enter winners) -- paste the key on that page:
     $URL/admin
     key: $(grep '^ADMIN_KEY=' .env | cut -d= -f2-)

   On this Mac: http://127.0.0.1:$PORT
  ────────────────────────────────────────────────────────────

  Keep this window open and the Mac awake. Ctrl+C stops it.

  This URL is new. Any link from an earlier run is now dead and will
  show "Cloudflare Tunnel error 1033" -- send these, not older ones.
  The current URL is also saved in .tunnel-url

EOF

wait "$TUNNEL_PID"
