#!/usr/bin/env bash
#
# Start Document to Speech: backend API + web UI, then open the UI in your browser.
#
#   ./start.sh               start everything and open the browser
#   ./start.sh --no-browser  start everything but don't open a browser (e.g. over SSH)
#
# You never need to manage ports: a leftover copy of Document to Speech is stopped
# automatically, and if another program is using a port, the next free one is used.
# Press Ctrl+C to stop both servers.

OPEN_BROWSER=true

for arg in "$@"; do
    case "$arg" in
        --no-browser) OPEN_BROWSER=false ;;
        -h|--help) sed -n '3,10p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "Unknown option: $arg (try --help)" >&2; exit 1 ;;
    esac
done

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR" || exit 1

PID_FILE=".run/start.pids"          # PIDs of the copy started last time

# --- settings: preferred ports come from .env.example (defaults), then .env (yours) ------
set -a
# shellcheck disable=SC1091
[ -f .env.example ] && . ./.env.example
# shellcheck disable=SC1091
[ -f .env ] && . ./.env
set +a
PREFERRED_BACKEND_PORT="${BACKEND_PORT:-5000}"
PREFERRED_FRONTEND_PORT="${FRONTEND_PORT:-8080}"

# --- find the virtual environment's Python ------------------------------------
if [ -x venv/bin/python ]; then
    PY=venv/bin/python
elif [ -x venv/Scripts/python.exe ]; then
    PY=venv/Scripts/python.exe
else
    echo "❌ No virtual environment found. Run ./SETUP.sh first." >&2
    exit 1
fi

# --- required system tools -------------------------------------------------------
missing_tools=""
{ command -v ffmpeg >/dev/null 2>&1 && command -v ffprobe >/dev/null 2>&1; } || missing_tools="$missing_tools ffmpeg"
command -v tesseract >/dev/null 2>&1 || missing_tools="$missing_tools tesseract"
if [ -n "$missing_tools" ]; then
    echo "⚠️  Missing system tools:$missing_tools"
    echo "   Without them, speed/volume adjustment and OCR (images, scanned PDFs) won't work."
    if [ -t 0 ]; then
        read -r -p "   Run ./SETUP.sh now to install them? [Y/n] " reply
        if [[ ! "$reply" =~ ^[Nn] ]]; then
            ./SETUP.sh --no-start || exit 1
        fi
    else
        echo "   Run ./SETUP.sh to install them."
    fi
fi

# --- stop a leftover copy of Document to Speech ---------------------------------
# Only PIDs this script recorded are touched, and only if they are still running
# the same program (a PID can be reused by an unrelated process after a reboot).
is_ours() {  # is_ours PID EXPECTED-COMMAND-SUBSTRING
    kill -0 "$1" 2>/dev/null && ps -o args= -p "$1" 2>/dev/null | grep -q -- "$2"
}

stop_previous_copy() {
    [ -f "$PID_FILE" ] || return 0
    local starter backend frontend pid stopped=false
    read -r starter backend frontend < "$PID_FILE"
    # Stop the old start.sh first: its own cleanup shuts its servers down
    if [ -n "$starter" ] && is_ours "$starter" "start.sh"; then
        kill "$starter" 2>/dev/null && stopped=true
    fi
    for pid_cmd in "$backend:run.py" "$frontend:frontend_server"; do
        pid="${pid_cmd%%:*}"
        if [ -n "$pid" ] && is_ours "$pid" "${pid_cmd#*:}"; then
            kill "$pid" 2>/dev/null && stopped=true
        fi
    done
    if [ "$stopped" = true ]; then
        echo "ℹ️  Stopped a copy of Document to Speech that was already running."
        # Wait (up to 5s) for the old processes to exit so their ports are released
        for _ in $(seq 1 50); do
            kill -0 "$starter" 2>/dev/null || kill -0 "$backend" 2>/dev/null \
                || kill -0 "$frontend" 2>/dev/null || break
            "$PY" -c "import time; time.sleep(0.1)"
        done
    fi
    rm -f "$PID_FILE"
}

# --- port helpers -------------------------------------------------------------
port_is_free() {
    "$PY" - "$1" <<'EOF'
import os, socket, sys
s = socket.socket()
# Match the servers (Python's HTTPServer sets SO_REUSEADDR): a port lingering in
# TIME_WAIT after a recent shutdown is reusable. Still fails if something is
# listening. (Not on Windows, where SO_REUSEADDR would let us steal a busy port.)
if os.name != "nt":
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
try:
    s.bind(("0.0.0.0", int(sys.argv[1])))
except OSError:
    sys.exit(1)
finally:
    s.close()
EOF
}

# First free port at or after $1 (checks 50 ports)
find_free_port() {
    local port=$1
    for _ in $(seq 1 50); do
        port_is_free "$port" && { echo "$port"; return 0; }
        port=$((port + 1))
    done
    return 1
}

# Best-effort name of the program listening on a port, for a friendly message
port_owner() {
    local pid=""
    if command -v lsof >/dev/null 2>&1; then
        pid=$(lsof -nP -t -iTCP:"$1" -sTCP:LISTEN 2>/dev/null | head -1)
    fi
    if [ -z "$pid" ] && command -v ss >/dev/null 2>&1; then
        pid=$(ss -ltnpH "sport = :$1" 2>/dev/null | grep -o 'pid=[0-9]*' | head -1 | cut -d= -f2)
    fi
    [ -n "$pid" ] && ps -o comm= -p "$pid" 2>/dev/null
}

choose_port() {  # choose_port PREFERRED LABEL -> prints chosen port; notes go to stderr
    local preferred=$1 label=$2 chosen owner
    chosen=$(find_free_port "$preferred") || {
        echo "❌ Couldn't find a free port for the $label near $preferred." >&2
        return 1
    }
    if [ "$chosen" != "$preferred" ]; then
        owner=$(port_owner "$preferred")
        echo "ℹ️  Port $preferred is used by another program${owner:+ ($owner)}; the $label will use port $chosen instead." >&2
    fi
    echo "$chosen"
}

stop_previous_copy
BACKEND_PORT=$(choose_port "$PREFERRED_BACKEND_PORT" "backend API") || exit 1
FRONTEND_PORT=$(choose_port "$PREFERRED_FRONTEND_PORT" "web UI") || exit 1

# --- start both servers -------------------------------------------------------
BACKEND_PID=""
FRONTEND_PID=""

cleanup() {
    trap - INT TERM EXIT
    echo ""
    echo "🛑 Stopping servers..."
    [ -n "$BACKEND_PID" ] && kill "$BACKEND_PID" 2>/dev/null
    [ -n "$FRONTEND_PID" ] && kill "$FRONTEND_PID" 2>/dev/null
    wait 2>/dev/null
    rm -f "$PID_FILE"
    echo "   Stopped."
}
trap cleanup EXIT
trap 'exit 130' INT TERM

# Prefix each server's output so it's clear which one logged what
# (a bash read loop, not awk: Ubuntu's default awk buffers input and delays the logs)
prefix() { while IFS= read -r line; do printf '%s%s\n' "$1" "$line"; done; }

echo "🎵 Starting Document to Speech..."
echo ""

export FRONTEND_PORT  # lets the backend's root page link to the UI
"$PY" -u run.py --port "$BACKEND_PORT" > >(prefix "[backend]  ") 2>&1 &
BACKEND_PID=$!

# Serves frontend/ plus a /config.js telling the UI which port the API is on
"$PY" -u -m backend.frontend_server --port "$FRONTEND_PORT" --api-port "$BACKEND_PORT" \
    > >(prefix "[frontend] ") 2>&1 &
FRONTEND_PID=$!

mkdir -p "$(dirname "$PID_FILE")"
echo "$$ $BACKEND_PID $FRONTEND_PID" > "$PID_FILE"

# --- wait until the backend reports healthy -----------------------------------
HEALTH_URL="http://localhost:$BACKEND_PORT/api/health"
healthy=false
for _ in $(seq 1 60); do
    if ! kill -0 "$BACKEND_PID" 2>/dev/null; then
        echo "❌ Backend exited during startup - see the [backend] lines above." >&2
        exit 1
    fi
    if "$PY" -c "import urllib.request; urllib.request.urlopen('$HEALTH_URL', timeout=1)" 2>/dev/null; then
        healthy=true
        break
    fi
    "$PY" -c "import time; time.sleep(0.5)"
done
if [ "$healthy" != true ]; then
    echo "❌ Backend did not become healthy within 30 seconds." >&2
    exit 1
fi

UI_URL="http://localhost:$FRONTEND_PORT"
echo ""
echo "================================================================"
echo "  ✅ Document to Speech is running"
echo ""
echo "  👉 Web UI (open this):  $UI_URL"
echo "     Backend API:         http://localhost:$BACKEND_PORT/api"
echo "     API health check:    $HEALTH_URL"
echo ""
echo "  The [backend] 'Running on' addresses are the API, not the UI."
echo "  Press Ctrl+C to stop both servers."
echo "================================================================"
echo ""

if [ "$OPEN_BROWSER" = true ]; then
    if ! "$PY" -m webbrowser -t "$UI_URL" >/dev/null 2>&1; then
        echo "⚠️  Couldn't open a browser automatically - open $UI_URL yourself."
    fi
fi

# --- keep running until Ctrl+C or one server dies -----------------------------
while kill -0 "$BACKEND_PID" 2>/dev/null && kill -0 "$FRONTEND_PID" 2>/dev/null; do
    sleep 1
done
kill -0 "$BACKEND_PID" 2>/dev/null || echo "❌ Backend stopped unexpectedly." >&2
kill -0 "$FRONTEND_PID" 2>/dev/null || echo "❌ Frontend stopped unexpectedly." >&2
exit 1
