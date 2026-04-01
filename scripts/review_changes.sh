#!/bin/sh
set -e

if [ -x ".venv/bin/python" ]; then
  PYTHON_BIN=".venv/bin/python"
else
  PYTHON_BIN="python3"
fi

echo "[review] Running test suite..."
if ! "$PYTHON_BIN" -m pytest -q; then
  echo "[review] Tests failed. Decision: REJECTED"
  exit 1
fi

echo "[review] Tests passed. Changed files:"
git --no-pager diff --name-only

echo "[review] Diff summary:"
git --no-pager diff --stat

while true; do
  printf "[review] Accept or reject current code changes? [a/r/v]: "
  read answer

  case "$answer" in
    a|A)
      echo "[review] Decision: ACCEPTED"
      exit 0
      ;;
    r|R)
      echo "[review] Decision: REJECTED"
      exit 1
      ;;
    v|V)
      git --no-pager diff
      ;;
    *)
      echo "Please choose: a (accept), r (reject), or v (view full diff)."
      ;;
  esac
done
