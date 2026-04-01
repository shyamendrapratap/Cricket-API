#!/bin/sh
set -e

MODE="${1:-disable}"

if [ "$MODE" = "enable" ]; then
	git config core.hooksPath .githooks
	echo "Git hooks enabled: core.hooksPath=.githooks"
elif [ "$MODE" = "disable" ]; then
	git config --unset core.hooksPath 2>/dev/null || true
	echo "Git hooks disabled for this repository"
else
	echo "Usage: ./scripts/setup_git_hooks.sh [enable|disable]"
	exit 1
fi
