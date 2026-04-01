#!/bin/sh
set -e

BASE_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
cd "$BASE_DIR"

if [ ! -d ".venv" ]; then
  python3 -m venv .venv
fi

"$BASE_DIR/.venv/bin/python" -m pip install --upgrade pip
"$BASE_DIR/.venv/bin/python" -m pip install -r requirements.txt

mkdir -p "$BASE_DIR/run" "$BASE_DIR/logs"

chmod +x "$BASE_DIR/start.sh" "$BASE_DIR/shutdown.sh" "$BASE_DIR/restart.sh" "$BASE_DIR/scripts/ops_scheduler.sh"

PLIST_DIR="$HOME/Library/LaunchAgents"
PLIST_PATH="$PLIST_DIR/com.cricketapi.ops.plist"
mkdir -p "$PLIST_DIR"

cat > "$PLIST_PATH" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
  <dict>
    <key>Label</key>
    <string>com.cricketapi.ops</string>
    <key>ProgramArguments</key>
    <array>
      <string>/bin/sh</string>
      <string>$BASE_DIR/scripts/ops_scheduler.sh</string>
    </array>
    <key>RunAtLoad</key>
    <true/>
    <key>StartInterval</key>
    <integer>300</integer>
    <key>StandardOutPath</key>
    <string>$BASE_DIR/logs/ops_scheduler.out.log</string>
    <key>StandardErrorPath</key>
    <string>$BASE_DIR/logs/ops_scheduler.err.log</string>
  </dict>
</plist>
EOF

launchctl bootout "gui/$(id -u)" "$PLIST_PATH" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST_PATH"

echo "Setup complete."
echo "- App management: ./start.sh ./shutdown.sh ./restart.sh"
echo "- Scheduler active: restart daily after 19:00 IST"
