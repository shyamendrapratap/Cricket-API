#!/bin/sh
set -e

BASE_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"

"$BASE_DIR/shutdown.sh" || true
"$BASE_DIR/start.sh"
