#!/bin/sh
set -e

BASE_DIR="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
STATE_FILE="$BASE_DIR/run/last_restart_ist.txt"

mkdir -p "$BASE_DIR/run"

IST_HHMM="$(TZ=Asia/Kolkata date +%H:%M)"
IST_DATE="$(TZ=Asia/Kolkata date +%F)"

if [ "$IST_HHMM" ">=" "19:00" ]; then
  LAST_DATE=""
  if [ -f "$STATE_FILE" ]; then
    LAST_DATE="$(cat "$STATE_FILE")"
  fi
  if [ "$LAST_DATE" != "$IST_DATE" ]; then
    "$BASE_DIR/restart.sh" >/dev/null 2>&1 || true
    echo "$IST_DATE" > "$STATE_FILE"
    exit 0
  fi
fi

"$BASE_DIR/start.sh" >/dev/null 2>&1 || true
