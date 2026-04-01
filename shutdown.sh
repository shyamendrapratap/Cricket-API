#!/bin/sh
set -e

BASE_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
PID_FILE="$BASE_DIR/run/app.pid"

if [ ! -f "$PID_FILE" ]; then
  echo "No PID file found. App may already be stopped."
  exit 0
fi

PID="$(cat "$PID_FILE")"
if [ -z "$PID" ]; then
  rm -f "$PID_FILE"
  echo "Empty PID file removed."
  exit 0
fi

if kill -0 "$PID" 2>/dev/null; then
  kill "$PID"
  sleep 2
  if kill -0 "$PID" 2>/dev/null; then
    kill -9 "$PID"
  fi
  echo "App stopped. PID=$PID"
else
  echo "Process not running. Cleaning stale PID file."
fi

rm -f "$PID_FILE"
