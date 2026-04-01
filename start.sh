#!/bin/sh
set -e

BASE_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
cd "$BASE_DIR"

PID_FILE="$BASE_DIR/run/app.pid"
LOG_FILE="$BASE_DIR/logs/app.log"

mkdir -p "$BASE_DIR/run" "$BASE_DIR/logs"

if [ -f "$PID_FILE" ]; then
  PID="$(cat "$PID_FILE")"
  if [ -n "$PID" ] && kill -0 "$PID" 2>/dev/null; then
    echo "App already running with PID $PID"
    exit 0
  fi
  rm -f "$PID_FILE"
fi

if [ ! -x "$BASE_DIR/.venv/bin/python" ]; then
  echo "Virtual environment not found. Run ./setup.sh first."
  exit 1
fi

nohup "$BASE_DIR/.venv/bin/python" "$BASE_DIR/main.py" >> "$LOG_FILE" 2>&1 &
NEW_PID=$!
echo "$NEW_PID" > "$PID_FILE"

echo "App started. PID=$NEW_PID"
