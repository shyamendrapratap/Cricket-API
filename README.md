# Cricket API and IPL Prediction Platform

Flask-based cricket platform with:

- public cricket APIs (`/live`, `/schedule`, `/players/<name>`)
- employee/admin authentication
- IPL prediction game (winner, top runs, top wickets, player of the match)
- auto scoring and leaderboard with deterministic tie-break rules
- low-hit Cricbuzz sync strategy and local operational scripts

## Features

### Public APIs
- `GET /health`
- `GET /live`
- `GET /schedule`
- `GET /players/<player_name>`

### Auth and Admin
- employee/admin roles
- first-login password reset flow
- forgot-password + signed reset links
- employee lifecycle: create, archive, recover, delete

### IPL Prediction Game
- prediction opens: 19.5 hours before match start
- prediction closes: 30 minutes after match start
- scored fields:
  - winner
  - top run scorer
  - top wicket taker
  - player of the match

### Scoring and Tie-Break
- base points: `5` per correct field
- bonus: `+1` for each full 4-hour block remaining before prediction deadline
- leaderboard tie-break order:
  1. higher total points
  2. higher cumulative exact-time advantage (correct fields weighted)
  3. earlier successful submission timestamp
  4. username (deterministic fallback)

## Quick Start

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python main.py
```

Default local URL: `http://127.0.0.1:5000`

## Operational Scripts

```bash
./setup.sh      # install deps and configure macOS launchd scheduler
./start.sh      # start app in background
./shutdown.sh   # stop app
./restart.sh    # restart app
```

Scheduler behavior after `./setup.sh`:
- checks every 5 minutes
- restarts app daily after 19:00 IST
- keeps app running continuously

## Security and Compliance Hygiene

- runtime logs, local DB files, `.env`, caches, and PID files are gitignored
- local reset/credential outbox is written to `logs/sent_emails.log` (dev-only)
- session/security headers and login lockout protections are enabled in app config

See [SECURITY.md](SECURITY.md) for handling guidance.

## Configuration

Create a local `.env` from template:

```bash
cp .env.example .env
```

Important variables:
- `SECRET_KEY`
- `PASSWORD_RESET_SALT`
- `DATABASE_URL`
- `SESSION_COOKIE_SECURE`
- `IPL_FULL_SYNC_INTERVAL_SECONDS`
- `IPL_LIVE_SYNC_INTERVAL_SECONDS`
- `IPL_WINNER_SYNC_INTERVAL_SECONDS`

## Testing

```bash
.venv/bin/python -m pytest -q
```

Manual review gate:

```bash
./scripts/review_changes.sh
```

## License

This project is licensed under the MIT License. See [LICENSE](LICENSE).