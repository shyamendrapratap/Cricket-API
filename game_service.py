from datetime import datetime, timedelta, timezone
from functools import lru_cache
import json
import re
import threading
from types import SimpleNamespace

import requests
from dateutil import parser as dt_parser
from flask import current_app
from sqlalchemy.orm import joinedload

from extensions import db
from models import Match, MatchResult, Prediction, User

REQUEST_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}

IPL_SERIES_ID = 9241
IPL_SERIES_MATCHES_URL = "https://www.cricbuzz.com/cricket-series/9241/indian-premier-league-2026/matches"
IPL_TEAM_NAMES = {
    "Chennai Super Kings",
    "Delhi Capitals",
    "Gujarat Titans",
    "Kolkata Knight Riders",
    "Lucknow Super Giants",
    "Mumbai Indians",
    "Punjab Kings",
    "Rajasthan Royals",
    "Royal Challengers Bengaluru",
    "Sunrisers Hyderabad",
}

IPL_TEAM_IDS = {
    "Chennai Super Kings": 58,
    "Delhi Capitals": 61,
    "Gujarat Titans": 971,
    "Kolkata Knight Riders": 63,
    "Lucknow Super Giants": 966,
    "Mumbai Indians": 62,
    "Punjab Kings": 65,
    "Rajasthan Royals": 64,
    "Royal Challengers Bengaluru": 59,
    "Sunrisers Hyderabad": 255,
}

BASE_POINTS_PER_CORRECT_FIELD = 5.0
PREDICTION_OPEN_BEFORE_START = timedelta(hours=19, minutes=30)
PREDICTION_CLOSE_AFTER_START = timedelta(minutes=30)
PREDICTION_WINDOW_SECONDS = int(
    (PREDICTION_OPEN_BEFORE_START + PREDICTION_CLOSE_AFTER_START).total_seconds()
)  # 20 hours
BONUS_BLOCK_SECONDS = 4 * 60 * 60  # 1 bonus point per full 4 hours remaining

_sync_lock = threading.Lock()
_last_full_sync_at = None
_last_live_sync_at = None
_last_winner_sync_at = None


def _utc_now():
    return datetime.now(timezone.utc)


def _should_run(last_run_at, interval_seconds, now_utc):
    if last_run_at is None:
        return True
    return (now_utc - last_run_at).total_seconds() >= max(1, int(interval_seconds))


def _fetch_text(url):
    response = requests.get(url, headers=REQUEST_HEADERS, timeout=20)
    response.raise_for_status()
    return response.text


def _extract_json_array_with_regex(text, pattern):
    match = re.search(pattern, text, re.S)
    if not match:
        return []
    segment = f"[{match.group(1)}]"
    normalized = segment.replace('\\"', '"').replace('\\/', '/')
    return json.loads(normalized)


def _to_utc_datetime(value):
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value / 1000.0, tz=timezone.utc)

    as_string = str(value)
    if as_string.isdigit():
        return datetime.fromtimestamp(int(as_string) / 1000.0, tz=timezone.utc)

    dt = dt_parser.parse(as_string)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _ensure_utc(dt_value):
    """Normalize DB/runtime datetime values to timezone-aware UTC."""
    if dt_value is None:
        return None
    if dt_value.tzinfo is None:
        return dt_value.replace(tzinfo=timezone.utc)
    return dt_value.astimezone(timezone.utc)


def _is_ipl(series_name):
    lower = (series_name or "").lower()
    return "ipl" in lower or "indian premier league" in lower


def _is_ipl_team_name(team_name):
    return bool(team_name and team_name.strip() in IPL_TEAM_NAMES)


def _slugify_team_name(team_name):
    slug = (team_name or "").strip().lower()
    slug = re.sub(r"[^a-z0-9]+", "-", slug)
    return slug.strip("-")


@lru_cache(maxsize=64)
def _fetch_team_players_from_team_page(team_name):
    if not _is_ipl_team_name(team_name):
        return []

    team_id = IPL_TEAM_IDS.get(team_name)
    if not team_id:
        return []

    team_slug = _slugify_team_name(team_name)
    players_url = f"https://www.cricbuzz.com/cricket-team/{team_slug}/{team_id}/players"
    try:
        source = _fetch_text(players_url)
    except Exception:
        return []

    names = []
    seen = set()

    # Prefer encoded stream payload format present on current Cricbuzz pages.
    for match in re.finditer(r'href\\":\\"/profiles/\\d+/[^\\"]+\\",\\"title\\":\\"([^\\"]+)\\"', source):
        name = match.group(1).strip()
        if name and name not in seen:
            seen.add(name)
            names.append(name)

    if names:
        return names

    # Fallback for non-encoded anchors.
    for match in re.finditer(r'href="/profiles/\d+/[^"]+"[^>]*title="([^"]+)"', source):
        name = match.group(1).strip()
        if name and name not in seen:
            seen.add(name)
            names.append(name)

    return names


def _map_status_from_state(state_text):
    state = (state_text or "").lower()
    if "complete" in state:
        return "completed"
    if "progress" in state or "live" in state:
        return "live"
    return "upcoming"


def _extract_winner_from_status(status_text, team1=None, team2=None):
    if not status_text:
        return None

    text = status_text.strip()
    patterns = [
        r"^(.+?)\s+won\b",
        r"^(.+?)\s+beat(?:s)?\b",
        r"^(.+?)\s+defeated\b",
    ]
    for pattern in patterns:
        match = re.match(pattern, text, re.IGNORECASE)
        if match:
            return match.group(1).strip()

    for candidate in [team1, team2]:
        if candidate and candidate.lower() in text.lower():
            return candidate

    return None


def _fetch_completed_winner_from_scorecard(match):
    if not match.external_id:
        return None, None

    scorecard_url = f"https://www.cricbuzz.com/live-cricket-scorecard/{match.external_id}"
    try:
        source = _fetch_text(scorecard_url)
    except Exception:
        return None, None

    match_id = str(match.external_id)
    winning_team_patterns = [
        rf'"matchHeader":\{{.*?"matchId":{match_id}.*?"winningTeam":"([^"]+)"',
        rf'\\"matchHeader\\":\{{.*?\\"matchId\\":{match_id}.*?\\"winningTeam\\":\\"([^\\"]+)\\"',
    ]
    status_patterns = [
        rf'"matchHeader":\{{.*?"matchId":{match_id}.*?"status":"([^"]+)"',
        rf'\\"matchHeader\\":\{{.*?\\"matchId\\":{match_id}.*?\\"status\\":\\"([^\\"]+)\\"',
    ]

    winner_team = None
    status_text = None

    for pattern in winning_team_patterns:
        match_obj = re.search(pattern, source, re.IGNORECASE)
        if match_obj:
            winner_team = match_obj.group(1).strip()
            break

    for pattern in status_patterns:
        match_obj = re.search(pattern, source, re.IGNORECASE)
        if match_obj:
            status_text = match_obj.group(1).strip()
            break

    if status_text and "won" not in status_text.lower():
        status_text = None

    if not winner_team and status_text:
        winner_team = _extract_winner_from_status(status_text, match.team1, match.team2)

    return winner_team, status_text


@lru_cache(maxsize=256)
def _fetch_match_prediction_options_by_external_id(external_id, team1_fallback, team2_fallback):
    winner_options = [team1_fallback, team2_fallback]
    player_options = []
    player_teams = {}

    if not external_id:
        return {
            "winner_options": [name for name in winner_options if name],
            "player_options": [],
            "player_teams": {},
        }

    squads_url = f"https://www.cricbuzz.com/cricket-match-squads/{external_id}"
    try:
        source = _fetch_text(squads_url)
    except Exception:
        return {
            "winner_options": [name for name in winner_options if name],
            "player_options": [],
            "player_teams": {},
        }

    squad_blocks = []
    for team_key in ("team1", "team2"):
        block_match = re.search(
            rf'\\"{team_key}\\":\{{\\"team\\":\{{.*?\\"teamName\\":\\"([^\\"]+)\\".*?\}},\\"players\\":\{{\\"Squad\\":\[(.*?)\]\}}',
            source,
            re.S,
        )
        if not block_match:
            continue
        team_name = block_match.group(1).strip()
        if not _is_ipl_team_name(team_name):
            continue
        squad_blocks.append((team_name, block_match.group(2)))

    if squad_blocks:
        winner_options = [team_name for team_name, _ in squad_blocks]

    seen = set()
    for team_name, block in squad_blocks:
        players = []
        try:
            decoded = f"[{block}]".replace('\\"', '"').replace('\\/', '/')
            players = json.loads(decoded)
        except Exception:
            players = []

        for player in players:
            if not isinstance(player, dict):
                continue

            role = (player.get("role") or "").strip()
            profile_url = (player.get("profileUrl") or "").strip()
            name = (player.get("name") or "").strip()

            # Keep only player profile entries; exclude support/coaching roles.
            if not name or not profile_url.startswith("/profiles/"):
                continue
            role_lower = role.lower()
            if any(tag in role_lower for tag in ["coach", "support", "trainer", "analyst", "manager", "physio"]):
                continue

            if name not in seen:
                seen.add(name)
                player_options.append(name)
                player_teams[name] = []

            if team_name not in player_teams[name]:
                player_teams[name].append(team_name)

    winner_options = [name for name in winner_options if _is_ipl_team_name(name)]

    if not player_options:
        for team_name in winner_options:
            for player_name in _fetch_team_players_from_team_page(team_name):
                if player_name not in seen:
                    seen.add(player_name)
                    player_options.append(player_name)
                    player_teams[player_name] = []

                if team_name not in player_teams[player_name]:
                    player_teams[player_name].append(team_name)

    return {
        "winner_options": winner_options,
        "player_options": player_options,
        "player_teams": player_teams,
    }


def fetch_match_prediction_options(match):
    # Hard guard: expose squad-based options only while prediction window is open.
    if not is_prediction_open(match):
        return {"winner_options": [], "player_options": [], "player_teams": {}}

    return _fetch_match_prediction_options_by_external_id(
        match.external_id or "",
        match.team1 or "",
        match.team2 or "",
    )


def sync_ipl_matches(force=False):
    global _last_full_sync_at, _last_live_sync_at, _last_winner_sync_at

    now_utc = _utc_now()
    full_interval = current_app.config.get("IPL_FULL_SYNC_INTERVAL_SECONDS", 1800)
    live_interval = current_app.config.get("IPL_LIVE_SYNC_INTERVAL_SECONDS", 120)
    winner_interval = current_app.config.get("IPL_WINNER_SYNC_INTERVAL_SECONDS", 900)

    created_or_updated = 0
    changed = False

    with _sync_lock:
        if force or _should_run(_last_full_sync_at, full_interval, now_utc):
            created_or_updated += _sync_ipl_series_matches_full()
            created_or_updated += _sync_schedule_matches()
            _last_full_sync_at = now_utc
            changed = True

        if force or _should_run(_last_live_sync_at, live_interval, now_utc):
            _sync_live_statuses()
            _last_live_sync_at = now_utc
            changed = True

        if force or _should_run(_last_winner_sync_at, winner_interval, now_utc):
            _backfill_completed_winners()
            _last_winner_sync_at = now_utc
            changed = True

        if changed:
            db.session.commit()

    return created_or_updated


def _sync_schedule_matches():
    created_or_updated = 0
    schedule_url = "https://www.cricbuzz.com/cricket-schedule/upcoming-series/league"
    text = _fetch_text(schedule_url)

    schedule_rows = _extract_json_array_with_regex(
        text,
        r'\\"matchScheduleMap\\":\[(.*?)\],\\"startDt\\"',
    )

    for day in schedule_rows:
        wrapper = day.get("scheduleAdWrapper", {})
        for series in wrapper.get("matchScheduleList", []):
            series_name = series.get("seriesName", "")
            if not _is_ipl(series_name):
                continue

            for match_info in series.get("matchInfo", []):
                external_id = str(match_info.get("matchId"))
                if not external_id:
                    continue

                start_time = _to_utc_datetime(match_info.get("startDate"))
                venue_info = match_info.get("venueInfo", {})
                venue = ", ".join(
                    [part for part in [venue_info.get("ground"), venue_info.get("city")] if part]
                )

                team1 = match_info.get("team1", {}).get("teamName", "TBD")
                team2 = match_info.get("team2", {}).get("teamName", "TBD")

                row = Match.query.filter_by(external_id=external_id).first()
                if not row:
                    row = Match(external_id=external_id)
                    db.session.add(row)

                row.series_name = series_name
                row.match_desc = match_info.get("matchDesc", "")
                row.team1 = team1
                row.team2 = team2
                row.venue = venue
                row.start_time = start_time
                row.status = "upcoming"
                row.status_text = "Match not started"
                row.is_ipl = True
                created_or_updated += 1

    return created_or_updated


def _sync_ipl_series_matches_full():
    text = _fetch_text(IPL_SERIES_MATCHES_URL)

    try:
        day_groups = _extract_json_array_with_regex(
            text,
            r'\\"matchDetails\\":\[(.*?)\],\\"landingPosition\\"',
        )
    except Exception:
        day_groups = []

    created_or_updated = 0
    for group in day_groups:
        details_map = group.get("matchDetailsMap", {})
        for match_wrapper in details_map.get("match", []):
            info = match_wrapper.get("matchInfo", {})
            if int(info.get("seriesId", 0) or 0) != IPL_SERIES_ID:
                continue

            external_id = str(info.get("matchId") or "")
            if not external_id:
                continue

            row = Match.query.filter_by(external_id=external_id).first()
            if not row:
                row = Match(external_id=external_id)
                db.session.add(row)

            start_time = _to_utc_datetime(info.get("startDate"))
            venue_info = info.get("venueInfo", {})
            venue = ", ".join(
                [part for part in [venue_info.get("ground"), venue_info.get("city")] if part]
            )

            row.series_name = info.get("seriesName") or row.series_name or "IPL 2026"
            row.match_desc = info.get("matchDesc", row.match_desc or "")
            row.team1 = info.get("team1", {}).get("teamName", row.team1 or "TBD")
            row.team2 = info.get("team2", {}).get("teamName", row.team2 or "TBD")
            row.venue = venue or row.venue
            row.start_time = start_time
            row.status = _map_status_from_state(info.get("state"))
            row.status_text = info.get("status") or row.status_text
            row.is_ipl = True

            if row.status == "completed" and not row.winner_team:
                row.winner_team = _extract_winner_from_status(row.status_text, row.team1, row.team2)

            created_or_updated += 1

    return created_or_updated


def _backfill_completed_winners():
    rows = Match.query.filter(Match.status == "completed").all()
    for row in rows:
        if not row.winner_team:
            row.winner_team = _extract_winner_from_status(row.status_text, row.team1, row.team2)

        status_matches_teams = False
        if row.status_text:
            text_lower = row.status_text.lower()
            status_matches_teams = bool(
                (row.team1 and row.team1.lower() in text_lower)
                or (row.team2 and row.team2.lower() in text_lower)
                or (row.winner_team and row.winner_team.lower() in text_lower)
            )

        if row.winner_team and row.status_text and status_matches_teams:
            continue

        winner_team, status_text = _fetch_completed_winner_from_scorecard(row)
        if winner_team and not row.winner_team:
            row.winner_team = winner_team
        if status_text and (not row.status_text or not status_matches_teams):
            row.status_text = status_text


def _sync_live_statuses():
    live_url = "https://www.cricbuzz.com/cricket-match/live-scores"
    text = _fetch_text(live_url)

    live_rows = _extract_json_array_with_regex(
        text,
        r'\\"matches\\":\[(.*?)\],\\"responseLastUpdated\\"',
    )

    for group in live_rows:
        if isinstance(group, dict) and isinstance(group.get("match"), dict):
            info = group["match"].get("matchInfo", {})
            _apply_live_match_info(info)


def _apply_live_match_info(info):
    external_id = str(info.get("matchId", ""))
    if not external_id:
        return

    row = Match.query.filter_by(external_id=external_id).first()
    if not row:
        # Track new IPL match discovered via live feed.
        row = Match(external_id=external_id)
        db.session.add(row)

    series_name = info.get("seriesName", "")
    row.series_name = series_name
    row.match_desc = info.get("matchDesc", "")
    row.team1 = info.get("team1", {}).get("teamName", row.team1 or "TBD")
    row.team2 = info.get("team2", {}).get("teamName", row.team2 or "TBD")

    venue_info = info.get("venueInfo", {})
    row.venue = ", ".join([part for part in [venue_info.get("ground"), venue_info.get("city")] if part])

    if info.get("startDate"):
        row.start_time = _to_utc_datetime(info.get("startDate"))

    status_text = info.get("status") or info.get("shortStatus") or info.get("state") or ""
    row.status_text = status_text

    state = (info.get("state") or "").lower()
    if "progress" in state:
        row.status = "live"
    elif "complete" in state:
        row.status = "completed"
        row.winner_team = _extract_winner_from_status(status_text, row.team1, row.team2)
    else:
        row.status = "upcoming"

    row.is_ipl = _is_ipl(series_name) or row.is_ipl


def prediction_deadline(match):
    start_time = _ensure_utc(match.start_time)
    return start_time + PREDICTION_CLOSE_AFTER_START


def prediction_open_at(match):
    start_time = _ensure_utc(match.start_time)
    return start_time - PREDICTION_OPEN_BEFORE_START


def is_prediction_open(match, now=None):
    now = _ensure_utc(now or datetime.now(timezone.utc))
    open_at = prediction_open_at(match)
    return open_at <= now <= prediction_deadline(match)


def is_game_paused(match, now=None):
    now = _ensure_utc(now or datetime.now(timezone.utc))
    start_time = _ensure_utc(match.start_time)
    return now >= (start_time + timedelta(minutes=30))


def upsert_prediction(
    user_id,
    match,
    predicted_winner,
    predicted_top_runs,
    predicted_top_wickets,
    predicted_mom,
):
    if not is_prediction_open(match):
        raise ValueError("Predictions are closed for this match.")

    prediction = Prediction.query.filter_by(user_id=user_id, match_id=match.id).first()
    if not prediction:
        prediction = Prediction(user_id=user_id, match_id=match.id)
        db.session.add(prediction)

    prediction.predicted_winner = predicted_winner
    prediction.predicted_top_runs = predicted_top_runs
    prediction.predicted_top_wickets = predicted_top_wickets
    prediction.predicted_mom = predicted_mom
    prediction.created_at = datetime.now(timezone.utc)
    prediction.points = 0.0
    prediction.scored_at = None

    db.session.commit()
    return prediction


def set_match_result(match, winner, top_runs, top_wickets, man_of_match, finalized=True):
    result = MatchResult.query.filter_by(match_id=match.id).first()
    if not result:
        result = MatchResult(match_id=match.id)
        db.session.add(result)

    result.winner = winner
    result.top_runs = top_runs
    result.top_wickets = top_wickets
    result.man_of_match = man_of_match
    result.is_finalized = finalized

    match.status = "completed"
    match.winner_team = winner
    match.status_text = f"{winner} won"
    db.session.commit()


def _time_bonus(prediction, match):
    created_at = _ensure_utc(prediction.created_at)
    close_time = prediction_deadline(match)

    remaining_seconds = (close_time - created_at).total_seconds()
    remaining_seconds = max(0.0, min(float(PREDICTION_WINDOW_SECONDS), remaining_seconds))

    return float(int(remaining_seconds // BONUS_BLOCK_SECONDS))


def score_predictions_for_completed_matches():
    completed_matches = Match.query.filter(Match.status == "completed", Match.is_ipl == True).all()

    updated = 0
    for match in completed_matches:
        result = match.result

        # Scoring can proceed with whatever actuals are known.
        winner_actual = (result.winner if result else match.winner_team) or ""
        top_runs_actual = (result.top_runs if result else "") or ""
        top_wickets_actual = (result.top_wickets if result else "") or ""
        mom_actual = (result.man_of_match if result else "") or ""

        has_any_actual = any([winner_actual, top_runs_actual, top_wickets_actual, mom_actual])
        if not has_any_actual:
            continue

        predictions = Prediction.query.filter_by(match_id=match.id).all()
        for p in predictions:
            score = 0.0
            bonus_per_field = _time_bonus(p, match)

            if winner_actual and p.predicted_winner.strip().lower() == winner_actual.strip().lower():
                score += BASE_POINTS_PER_CORRECT_FIELD + bonus_per_field
            if top_runs_actual and p.predicted_top_runs.strip().lower() == top_runs_actual.strip().lower():
                score += BASE_POINTS_PER_CORRECT_FIELD + bonus_per_field
            if top_wickets_actual and p.predicted_top_wickets.strip().lower() == top_wickets_actual.strip().lower():
                score += BASE_POINTS_PER_CORRECT_FIELD + bonus_per_field
            if mom_actual and p.predicted_mom.strip().lower() == mom_actual.strip().lower():
                score += BASE_POINTS_PER_CORRECT_FIELD + bonus_per_field

            p.points = float(max(0.0, score))
            p.scored_at = datetime.now(timezone.utc)
            updated += 1

    db.session.commit()
    return updated


def leaderboard(limit=100):
    users = (
        User.query.options(joinedload(User.predictions).joinedload(Prediction.match)).filter(
            User.role == "employee",
            User.is_active == True,
            User.is_archived == False,
        )
        .all()
    )

    rows = []
    for user in users:
        predictions = list(user.predictions)
        total_points = float(sum((prediction.points or 0) for prediction in predictions))
        prediction_count = len(predictions)

        # Tie-breaker for equal total points:
        # 1) Exact remaining time per correctly predicted field (cumulative)
        # 2) Earliest successful submission timestamp
        tiebreak_seconds = 0.0
        earliest_success_epoch = None

        def _actuals_for_match(match):
            result = match.result if match else None
            winner_actual = (result.winner if result else match.winner_team) if match else None
            top_runs_actual = (result.top_runs if result else None) if match else None
            top_wickets_actual = (result.top_wickets if result else None) if match else None
            mom_actual = (result.man_of_match if result else None) if match else None
            return winner_actual, top_runs_actual, top_wickets_actual, mom_actual

        def _field_correct(predicted, actual):
            return bool(actual and predicted and predicted.strip().lower() == actual.strip().lower())

        for prediction in predictions:
            if not prediction.points or prediction.points <= 0 or not prediction.match:
                continue

            winner_actual, top_runs_actual, top_wickets_actual, mom_actual = _actuals_for_match(prediction.match)
            correct_fields = 0
            correct_fields += int(_field_correct(prediction.predicted_winner, winner_actual))
            correct_fields += int(_field_correct(prediction.predicted_top_runs, top_runs_actual))
            correct_fields += int(_field_correct(prediction.predicted_top_wickets, top_wickets_actual))
            correct_fields += int(_field_correct(prediction.predicted_mom, mom_actual))

            # Backward compatibility when only aggregate points exist (e.g. partial legacy data).
            if correct_fields == 0:
                correct_fields = 1

            created_at = _ensure_utc(prediction.created_at)
            close_time = prediction_deadline(prediction.match)
            remaining_seconds = max(0.0, (close_time - created_at).total_seconds())
            tiebreak_seconds += remaining_seconds * correct_fields

            created_epoch = created_at.timestamp()
            if earliest_success_epoch is None or created_epoch < earliest_success_epoch:
                earliest_success_epoch = created_epoch

        rows.append(
            SimpleNamespace(
                id=user.id,
                username=user.username,
                first_name=user.first_name,
                last_name=user.last_name,
                total_points=total_points,
                prediction_count=prediction_count,
                tiebreak_seconds=tiebreak_seconds,
                earliest_success_epoch=earliest_success_epoch,
            )
        )

    rows.sort(
        key=lambda row: (
            -row.total_points,
            -row.tiebreak_seconds,
            row.earliest_success_epoch if row.earliest_success_epoch is not None else float("inf"),
            row.username or "",
        )
    )
    return rows[:limit]


def top_five_winners():
    return leaderboard(limit=5)
