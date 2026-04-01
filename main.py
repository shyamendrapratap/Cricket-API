from datetime import datetime, timezone
from datetime import timedelta
from datetime import time as dt_time
import json
import re
import threading
import time
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup
from flask import (
    Flask,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from googlesearch import search
from sqlalchemy import text
from sqlalchemy import or_

from auth_service import (
    bootstrap_admin,
    create_employee,
    current_user,
    hash_password,
    login_required,
    role_required,
    send_forgot_password_email,
    send_admin_reset_link,
    reset_password_with_token,
    verify_password,
)
from config import Config
from extensions import db
from game_service import (
    fetch_match_prediction_options,
    leaderboard,
    prediction_deadline,
    prediction_open_at,
    is_game_paused,
    is_prediction_open,
    score_predictions_for_completed_matches,
    sync_ipl_matches,
    top_five_winners,
    upsert_prediction,
)
from models import Match, Prediction, User

app = Flask(__name__)
app.config.from_object(Config)
db.init_app(app)
_jobs_started = False
IST = ZoneInfo("Asia/Kolkata")
_auth_lock = threading.Lock()
_failed_login_attempts = {}


def _parse_hhmm(value):
    try:
        hour_text, minute_text = (value or "").split(":", 1)
        return dt_time(hour=int(hour_text), minute=int(minute_text))
    except Exception:
        return None


def is_maintenance_window(now_utc=None):
    if not app.config.get("MAINTENANCE_ENABLED", True):
        return False

    start_time = _parse_hhmm(app.config.get("MAINTENANCE_START_IST", "01:30"))
    end_time = _parse_hhmm(app.config.get("MAINTENANCE_END_IST", "05:30"))
    if not start_time or not end_time:
        return False

    now_ist = (now_utc or datetime.now(timezone.utc)).astimezone(IST)
    current = now_ist.time().replace(second=0, microsecond=0)

    if start_time <= end_time:
        return start_time <= current < end_time

    # Supports windows that cross midnight.
    return current >= start_time or current < end_time


@app.before_request
def enforce_maintenance_window():
    if request.path == "/health":
        return None

    if not is_maintenance_window():
        return None

    if request.path.startswith("/api/"):
        return jsonify({"error": "Maintenance window active. Please try again later."}), 503

    return render_template("maintenance.html"), 503


@app.after_request
def add_security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Cache-Control", "no-store")
    return response


def _client_ip():
    return request.headers.get("X-Forwarded-For", request.remote_addr or "unknown").split(",")[0].strip()


def _attempt_key(login_id):
    return f"{_client_ip()}::{(login_id or '').strip().lower()}"


def _is_locked_out(login_id):
    key = _attempt_key(login_id)
    max_attempts = int(app.config.get("LOGIN_MAX_ATTEMPTS", 5))
    lockout_seconds = int(app.config.get("LOGIN_LOCKOUT_SECONDS", 600))
    now = time.time()

    with _auth_lock:
        bucket = _failed_login_attempts.get(key)
        if not bucket:
            return False

        attempts, first_ts = bucket
        if now - first_ts > lockout_seconds:
            _failed_login_attempts.pop(key, None)
            return False
        return attempts >= max_attempts


def _register_failed_login(login_id):
    key = _attempt_key(login_id)
    lockout_seconds = int(app.config.get("LOGIN_LOCKOUT_SECONDS", 600))
    now = time.time()

    with _auth_lock:
        attempts, first_ts = _failed_login_attempts.get(key, (0, now))
        if now - first_ts > lockout_seconds:
            attempts, first_ts = 0, now
        _failed_login_attempts[key] = (attempts + 1, first_ts)


def _clear_failed_login(login_id):
    with _auth_lock:
        _failed_login_attempts.pop(_attempt_key(login_id), None)

REQUEST_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}


@app.context_processor
def inject_globals():
    return {"current_user": current_user(), "utc_now": datetime.now(timezone.utc)}


@app.template_filter("ist_datetime")
def ist_datetime(value, fmt="%Y-%m-%d %H:%M IST"):
    if not value:
        return "-"
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(IST).strftime(fmt)


@app.template_filter("score_display")
def score_display(value):
    if value is None:
        return "0"
    number = float(value)
    if number.is_integer():
        return str(int(number))
    return f"{number:.2f}".rstrip("0").rstrip(".")


def _extract_json_array_with_regex(text, pattern):
    match = re.search(pattern, text, re.S)
    if not match:
        return None
    return f"[{match.group(1)}]"


def _decode_embedded_json(segment):
    if not segment:
        return None
    normalized = segment.replace('\\"', '"').replace('\\/', '/')
    return json.loads(normalized)


def _safe_first_innings(team_score):
    if not isinstance(team_score, dict):
        return None
    innings = team_score.get("inngs1")
    if innings:
        return innings
    for value in team_score.values():
        if isinstance(value, dict):
            return value
    return None


def _format_team_score(team, score):
    label = team.get("teamSName") or team.get("teamName") or "TBD"
    innings = _safe_first_innings(score)
    if not innings:
        return label
    runs = innings.get("runs", "-")
    wickets = innings.get("wickets", "-")
    overs = innings.get("overs", "-")
    return f"{label} {runs}/{wickets} ({overs})"


def _get_text(url):
    response = requests.get(url, headers=REQUEST_HEADERS, timeout=20)
    response.raise_for_status()
    return response.text


def ensure_user_columns():
    """Backfill new user columns for existing SQLite databases without Alembic."""
    result = db.session.execute(text("PRAGMA table_info(user)"))
    existing = {row[1] for row in result.fetchall()}

    if "first_name" not in existing:
        db.session.execute(text("ALTER TABLE user ADD COLUMN first_name VARCHAR(80)"))
    if "last_name" not in existing:
        db.session.execute(text("ALTER TABLE user ADD COLUMN last_name VARCHAR(80)"))
    if "slack_recipient" not in existing:
        db.session.execute(text("ALTER TABLE user ADD COLUMN slack_recipient VARCHAR(120)"))
    if "username" not in existing:
        db.session.execute(text("ALTER TABLE user ADD COLUMN username VARCHAR(80)"))
    if "is_archived" not in existing:
        db.session.execute(text("ALTER TABLE user ADD COLUMN is_archived BOOLEAN DEFAULT 0"))
    if "archived_at" not in existing:
        db.session.execute(text("ALTER TABLE user ADD COLUMN archived_at DATETIME"))

    db.session.commit()


def ensure_match_columns():
    result = db.session.execute(text("PRAGMA table_info(match)"))
    existing = {row[1] for row in result.fetchall()}

    if "status_text" not in existing:
        db.session.execute(text("ALTER TABLE match ADD COLUMN status_text VARCHAR(255)"))
    if "winner_team" not in existing:
        db.session.execute(text("ALTER TABLE match ADD COLUMN winner_team VARCHAR(120)"))

    db.session.commit()


@app.route("/")
def website():
    # Old Cricket Hub landing page intentionally disabled.
    # return render_template("index.html")
    return redirect(url_for("dashboard"))


@app.route("/health")
def health():
    return jsonify({"status": "ok"})


@app.route("/players/<player_name>", methods=["GET"])
def get_player(player_name):
    query = f"{player_name} cricbuzz"
    profile_link = None
    try:
        results = search(query, num_results=5)
        for link in results:
            if "cricbuzz.com/profiles/" in link:
                profile_link = link
                break
        if not profile_link:
            return {"error": "No player profile found"}
    except Exception as exc:
        return {"error": f"Search failed: {str(exc)}"}

    c = requests.get(profile_link, headers=REQUEST_HEADERS, timeout=20).text
    cric = BeautifulSoup(c, "lxml")
    profile = cric.find("div", id="playerProfile")
    if not profile:
        return {"error": "Profile page parsing failed"}

    pc = profile.find("div", class_="cb-col cb-col-100 cb-bg-white")
    if not pc:
        return {"error": "Profile details unavailable"}

    name_tag = pc.find("h1", class_="cb-font-40")
    country_tag = pc.find("h3", class_="cb-font-18 text-gray")
    name = name_tag.text if name_tag else player_name
    country = country_tag.text if country_tag else "Unknown"

    image_url = None
    images = pc.find_all("img")
    for image in images:
        image_url = image.get("src")
        if image_url:
            break

    personal = cric.find_all("div", class_="cb-col cb-col-60 cb-lst-itm-sm")
    role = personal[2].text.strip() if len(personal) > 2 else "Unknown"

    icc = cric.find_all("div", class_="cb-col cb-col-25 cb-plyr-rank text-right")
    def rank_at(i):
        return icc[i].text.strip() if len(icc) > i else "-"

    summary = cric.find_all("div", class_="cb-plyr-tbl")
    if len(summary) < 2:
        return {"error": "Career summary unavailable"}

    batting = summary[0]
    bowling = summary[1]

    batting_stats = {}
    bat_rows = batting.find("tbody").find_all("tr") if batting.find("tbody") else []
    for row in bat_rows:
        cols = row.find_all("td")
        if len(cols) < 13:
            continue
        format_name = cols[0].text.strip().lower()
        batting_stats[format_name] = {
            "matches": cols[1].text.strip(),
            "runs": cols[3].text.strip(),
            "highest_score": cols[5].text.strip(),
            "average": cols[6].text.strip(),
            "strike_rate": cols[7].text.strip(),
            "hundreds": cols[12].text.strip(),
            "fifties": cols[11].text.strip(),
        }

    bowling_stats = {}
    bowl_rows = bowling.find("tbody").find_all("tr") if bowling.find("tbody") else []
    for row in bowl_rows:
        cols = row.find_all("td")
        if len(cols) < 12:
            continue
        format_name = cols[0].text.strip().lower()
        bowling_stats[format_name] = {
            "balls": cols[3].text.strip(),
            "runs": cols[4].text.strip(),
            "wickets": cols[5].text.strip(),
            "best_bowling_innings": cols[9].text.strip(),
            "economy": cols[7].text.strip(),
            "five_wickets": cols[11].text.strip(),
        }

    player_data = {
        "name": name,
        "country": country,
        "image": image_url,
        "role": role,
        "rankings": {
            "batting": {"test": rank_at(0), "odi": rank_at(1), "t20": rank_at(2)},
            "bowling": {"test": rank_at(3), "odi": rank_at(4), "t20": rank_at(5)},
        },
        "batting_stats": batting_stats,
        "bowling_stats": bowling_stats,
    }

    return jsonify(player_data)


@app.route("/schedule")
def schedule():
    link = "https://www.cricbuzz.com/cricket-schedule/upcoming-series/international"
    try:
        source = _get_text(link)
    except Exception:
        return jsonify([])

    page = BeautifulSoup(source, "lxml")
    matches = []
    match_containers = page.find_all("div", class_="cb-col-100 cb-col")
    for container in match_containers:
        date = container.find("div", class_="cb-lv-grn-strip text-bold")
        match_info = container.find("div", class_="cb-col-100 cb-col")
        if date and match_info:
            matches.append(f"{date.text.strip()} - {match_info.text.strip()}")

    if matches:
        return jsonify(matches)

    try:
        schedule_segment = _extract_json_array_with_regex(
            source,
            r'\\"matchScheduleMap\\":\[(.*?)\],\\"startDt\\"',
        )
        schedule_items = _decode_embedded_json(schedule_segment) or []
    except Exception:
        schedule_items = []

    parsed = []
    for day in schedule_items:
        wrapper = day.get("scheduleAdWrapper", {})
        date_text = wrapper.get("date", "Date TBD")
        for series in wrapper.get("matchScheduleList", []):
            series_name = series.get("seriesName", "")
            for match in series.get("matchInfo", []):
                team1 = match.get("team1", {}).get("teamName", "TBD")
                team2 = match.get("team2", {}).get("teamName", "TBD")
                desc = match.get("matchDesc", "Match")
                details = f"{team1} vs {team2}, {desc}".strip(", ")
                if series_name:
                    details = f"{details} ({series_name})"
                parsed.append(f"{date_text} - {details}")

    return jsonify(parsed[:50])


@app.route("/live")
def live_matches():
    link = "https://www.cricbuzz.com/cricket-match/live-scores"
    try:
        source = _get_text(link)
    except Exception:
        return jsonify([])

    page = BeautifulSoup(source, "lxml")
    container = page.find("div", class_="cb-col cb-col-100 cb-bg-white")
    if container:
        cards = container.find_all("div", class_="cb-scr-wll-chvrn cb-lv-scrs-col")
        parsed_legacy = [card.text.strip() for card in cards if card.text and card.text.strip()]
        if parsed_legacy:
            return jsonify(parsed_legacy)

    try:
        live_segment = _extract_json_array_with_regex(
            source,
            r'\\"matches\\":\[(.*?)\],\\"responseLastUpdated\\"',
        )
        live_groups = _decode_embedded_json(live_segment) or []
    except Exception:
        live_groups = []

    parsed = []

    def add_match_line(info, score):
        if not info:
            return
        team1 = info.get("team1", {})
        team2 = info.get("team2", {})
        status = info.get("status") or info.get("state") or ""
        left = _format_team_score(team1, score.get("team1Score", {}))
        right = _format_team_score(team2, score.get("team2Score", {}))
        line = f"{left} vs {right}"
        if status:
            line = f"{line} - {status}"
        parsed.append(line)

    for group in live_groups:
        if isinstance(group, dict) and isinstance(group.get("match"), dict):
            add_match_line(group["match"].get("matchInfo", {}), group["match"].get("matchScore", {}))

    return jsonify(parsed[:30])


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        login_id = request.form.get("login_id", "").strip()
        password = request.form.get("password", "")

        if _is_locked_out(login_id):
            flash("Too many failed login attempts. Please try again later.", "danger")
            return render_template("login.html")

        login_lower = login_id.lower()
        user = User.query.filter(
            User.is_active == True,
            User.is_archived == False,
            or_(User.username == login_id, User.email == login_lower),
        ).first()
        if not user or not verify_password(password, user.password_hash):
            _register_failed_login(login_id)
            flash("Invalid credentials.", "danger")
            return render_template("login.html")

        _clear_failed_login(login_id)

        session["user_id"] = user.id

        if user.must_reset_password:
            flash("First login detected. Please reset your password.", "warning")
            return redirect(url_for("change_password"))

        flash("Welcome back.", "success")
        if user.role == "admin":
            return redirect(url_for("admin_panel"))
        return redirect(url_for("game_page"))

    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    flash("You have been logged out.", "info")
    return redirect(url_for("login"))


@app.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        send_forgot_password_email(email)
        flash("If the email exists, a reset link has been sent.", "info")
        return redirect(url_for("login"))

    return render_template("forgot_password.html")


@app.route("/reset-password/<token>", methods=["GET", "POST"])
def reset_password(token):
    if request.method == "POST":
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")
        if len(password) < 8:
            flash("Password must be at least 8 characters.", "danger")
            return render_template("reset_password.html", token=token)
        if password != confirm_password:
            flash("Passwords do not match.", "danger")
            return render_template("reset_password.html", token=token)

        ok = reset_password_with_token(token, password)
        if not ok:
            flash("Invalid or expired token.", "danger")
            return redirect(url_for("forgot_password"))

        flash("Password reset successful. Please log in.", "success")
        return redirect(url_for("login"))

    return render_template("reset_password.html", token=token)


@app.route("/change-password", methods=["GET", "POST"])
@login_required
def change_password():
    user = current_user()
    if request.method == "POST":
        old_password = request.form.get("old_password", "")
        new_password = request.form.get("new_password", "")
        confirm_password = request.form.get("confirm_password", "")

        if not verify_password(old_password, user.password_hash):
            flash("Current password is incorrect.", "danger")
            return render_template("change_password.html")

        if len(new_password) < 8:
            flash("New password must be at least 8 characters.", "danger")
            return render_template("change_password.html")

        if new_password != confirm_password:
            flash("Passwords do not match.", "danger")
            return render_template("change_password.html")

        user.password_hash = hash_password(new_password)
        user.must_reset_password = False
        db.session.commit()

        flash("Password updated successfully.", "success")
        if user.role == "admin":
            return redirect(url_for("admin_panel"))
        return redirect(url_for("game_page"))

    return render_template("change_password.html")


@app.route("/dashboard")
@login_required
def dashboard():
    user = current_user()
    if user and user.role == "admin":
        return redirect(url_for("admin_panel"))

    # Keep dashboard scores aligned with leaderboard and latest match state.
    try:
        sync_ipl_matches()
    except Exception as exc:
        app.logger.warning("Dashboard sync failed: %s", exc)
    try:
        score_predictions_for_completed_matches()
    except Exception as exc:
        app.logger.warning("Dashboard scoring refresh failed: %s", exc)

    matches = Match.query.filter_by(is_ipl=True).order_by(Match.start_time.desc()).all()
    predictions = Prediction.query.filter_by(user_id=user.id).all()
    predictions_by_match = {p.match_id: p for p in predictions}

    now_utc = datetime.now(timezone.utc)
    today = now_utc.date()
    max_date = today + timedelta(days=2)

    user_predictions = []
    for match in matches:
        start_time = match.start_time
        if start_time.tzinfo is None:
            start_time = start_time.replace(tzinfo=timezone.utc)

        # Keep dashboard focused on active window and completed history.
        if match.status != "completed" and start_time.date() > max_date:
            continue

        prediction = predictions_by_match.get(match.id)
        open_at = prediction_open_at(match)
        close_at = prediction_deadline(match)
        ongoing_cutoff = start_time + timedelta(minutes=30)
        prediction_open = open_at <= now_utc <= close_at

        if match.status == "completed":
            match_phase = "Completed"
            prediction_status = "✅ Closed"
            prediction_note = "Prediction closed"
        elif now_utc < start_time:
            match_phase = "Upcoming"
            if now_utc < open_at:
                prediction_status = "⏳ Opening Soon"
                prediction_note = "Prediction window opens 19.5 hours before start"
            else:
                prediction_status = "🟡 Submitted" if prediction else "🟡 Open"
                prediction_note = "You can update until 30 minutes after match start"
        elif now_utc <= ongoing_cutoff:
            match_phase = "Ongoing (till 30 min)"
            prediction_status = "🟡 Submitted" if prediction else "🟡 Open"
            prediction_note = "Prediction still allowed"
        else:
            match_phase = "Ongoing (after 30 min)"
            prediction_status = "🔒 Closed"
            prediction_note = "Prediction window closed"

        user_predictions.append(
            {
                "match": match,
                "prediction": prediction,
                "match_phase": match_phase,
                "prediction_status": prediction_status,
                "prediction_note": prediction_note,
                "open_at": open_at,
                "deadline": close_at,
                "prediction_open": prediction_open,
            }
        )

    user_predictions.sort(
        key=lambda row: (
            0 if row["prediction_open"] else 1,
            -row["match"].start_time.replace(tzinfo=timezone.utc).timestamp()
            if row["match"].start_time.tzinfo is None
            else -row["match"].start_time.timestamp(),
        )
    )
    rows = leaderboard(limit=10)
    return render_template("dashboard.html", leaderboard_rows=rows, user_predictions=user_predictions)


@app.route("/admin")
@login_required
@role_required("admin")
def admin_panel():
    employees = User.query.filter(User.role == "employee").order_by(User.created_at.desc()).all()

    employee_rows = []
    now_utc = datetime.now(timezone.utc)
    for emp in employees:
        archived_at = emp.archived_at
        if archived_at and archived_at.tzinfo is None:
            archived_at = archived_at.replace(tzinfo=timezone.utc)
        delete_after = (archived_at + timedelta(hours=2)) if archived_at else None
        can_delete = bool(delete_after and now_utc >= delete_after)

        employee_rows.append(
            {
                "user": emp,
                "delete_after": delete_after,
                "can_delete": can_delete,
            }
        )

    return render_template("admin.html", employees=employee_rows)


@app.route("/admin/employees", methods=["POST"])
@login_required
@role_required("admin")
def admin_create_employee():
    username = request.form.get("username", "").strip()
    first_name = request.form.get("first_name", "").strip()
    last_name = request.form.get("last_name", "").strip()

    if not username:
        flash("Username is required.", "danger")
        return redirect(url_for("admin_panel"))

    if not first_name or not last_name:
        flash("First and Last name are required.", "danger")
        return redirect(url_for("admin_panel"))

    try:
        user, temp_password = create_employee(
            username,
            first_name,
            last_name,
        )
    except ValueError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("admin_panel"))

    flash(
        (
            f"User created: {user.full_name} | username: {user.username} | "
            f"temporary password: {temp_password}. Ask user to change password at first login."
        ),
        "success",
    )
    return redirect(url_for("admin_panel"))


@app.route("/admin/employees/<int:user_id>/send-reset", methods=["POST"])
@login_required
@role_required("admin")
def admin_send_user_reset(user_id):
    user = db.session.get(User, user_id)
    if not user or user.role != "employee":
        flash("Employee not found.", "danger")
        return redirect(url_for("admin_panel"))

    reset_link = send_admin_reset_link(user)
    flash(
        f"Manual reset link for {user.username}: {reset_link}",
        "info",
    )
    return redirect(url_for("admin_panel"))


@app.route("/admin/employees/<int:user_id>/archive", methods=["POST"])
@login_required
@role_required("admin")
def admin_archive_user(user_id):
    user = db.session.get(User, user_id)
    if not user or user.role != "employee":
        flash("Employee not found.", "danger")
        return redirect(url_for("admin_panel"))

    user.is_archived = True
    user.is_active = False
    user.archived_at = datetime.now(timezone.utc)
    db.session.commit()
    flash(f"User archived: {user.username}", "warning")
    return redirect(url_for("admin_panel"))


@app.route("/admin/employees/<int:user_id>/recover", methods=["POST"])
@login_required
@role_required("admin")
def admin_recover_user(user_id):
    user = db.session.get(User, user_id)
    if not user or user.role != "employee":
        flash("Employee not found.", "danger")
        return redirect(url_for("admin_panel"))

    user.is_archived = False
    user.is_active = True
    user.archived_at = None
    db.session.commit()
    flash(f"User recovered: {user.username}", "success")
    return redirect(url_for("admin_panel"))


@app.route("/admin/employees/<int:user_id>/delete", methods=["POST"])
@login_required
@role_required("admin")
def admin_delete_user(user_id):
    user = db.session.get(User, user_id)
    if not user or user.role != "employee":
        flash("Employee not found.", "danger")
        return redirect(url_for("admin_panel"))

    if not user.is_archived or not user.archived_at:
        flash("User must be archived before deletion.", "danger")
        return redirect(url_for("admin_panel"))

    archived_at = user.archived_at
    if archived_at.tzinfo is None:
        archived_at = archived_at.replace(tzinfo=timezone.utc)

    if datetime.now(timezone.utc) < (archived_at + timedelta(hours=2)):
        flash("Deletion allowed only after 2 hours from archival.", "danger")
        return redirect(url_for("admin_panel"))

    db.session.delete(user)
    db.session.commit()
    flash("User deleted permanently.", "danger")
    return redirect(url_for("admin_panel"))


@app.route("/game")
@login_required
def game_page():
    try:
        sync_ipl_matches()
    except Exception as exc:
        app.logger.warning("Game page sync failed: %s", exc)

    matches = Match.query.filter_by(is_ipl=True).order_by(Match.start_time.desc()).all()
    user = current_user()

    existing_predictions = {p.match_id: p for p in user.predictions}

    annotated = []
    now_utc = datetime.now(timezone.utc)
    today = now_utc.date()
    max_date = today + timedelta(days=2)

    annotated = []

    for m in matches:
        start_time = m.start_time
        if start_time.tzinfo is None:
            start_time = start_time.replace(tzinfo=timezone.utc)
        prediction = existing_predictions.get(m.id)
        open_at = prediction_open_at(m)
        close_at = prediction_deadline(m)
        ongoing_cutoff = start_time + timedelta(minutes=30)

        prediction_open = open_at <= now_utc <= close_at

        # Future listing window: only today, tomorrow, day after tomorrow.
        if m.status != "completed" and start_time.date() > max_date:
            continue

        if m.status == "completed":
            status_label = "Completed"
            status_badge = "success"
            status_note = "✅ Closed"
            status_order = 0
        elif now_utc < start_time and now_utc < open_at:
            status_label = "Upcoming"
            status_badge = "secondary"
            status_note = "⏳ Opening Soon | Opens 19.5 hours before start"
            status_order = 3
        elif now_utc < start_time:
            status_label = "Upcoming"
            status_badge = "warning"
            status_note = "🟡 Submitted | Editable until 30 minutes after start" if prediction else "🟡 Open | Submit until 30 minutes after start"
            status_order = 2
        elif now_utc <= ongoing_cutoff:
            status_label = "Ongoing (till 30 min)"
            status_badge = "warning"
            status_note = "🟡 Submitted | Editable until deadline" if prediction else "🟡 Open | Prediction still allowed"
            status_order = 1
        else:
            status_label = "Ongoing (after 30 min)"
            status_badge = "danger"
            status_note = "🔒 Closed"
            status_order = 2

        row_data = {
            "match": m,
            "prediction": prediction,
            "deadline": prediction_deadline(m),
            "prediction_open": prediction_open,
            "game_paused": is_game_paused(m),
            "status_label": status_label,
            "status_badge": status_badge,
            "status_note": status_note,
            "status_order": status_order,
            "options": fetch_match_prediction_options(m) if prediction_open else None,
        }

        annotated.append(row_data)

    annotated.sort(
        key=lambda row: (
            0 if row["prediction_open"] else 1,
            -row["match"].start_time.replace(tzinfo=timezone.utc).timestamp()
            if row["match"].start_time.tzinfo is None
            else -row["match"].start_time.timestamp(),
        )
    )

    return render_template("game.html", rows=annotated)


@app.route("/ipl-schedule")
@login_required
def ipl_schedule_page():
    try:
        sync_ipl_matches()
    except Exception as exc:
        app.logger.warning("IPL schedule sync failed: %s", exc)

    matches = Match.query.filter_by(is_ipl=True).order_by(Match.start_time.asc()).all()

    rows = []
    now_utc = datetime.now(timezone.utc)
    for match in matches:
        start_time = match.start_time
        if start_time.tzinfo is None:
            start_time = start_time.replace(tzinfo=timezone.utc)

        winner = match.winner_team or (match.result.winner if match.result else None)
        if match.status == "completed":
            stage = "Completed"
        elif now_utc < start_time:
            stage = "Upcoming"
        else:
            stage = "Ongoing"

        rows.append(
            {
                "match": match,
                "stage": stage,
                "winner": winner or "-",
            }
        )

    return render_template("ipl_schedule.html", rows=rows)


@app.route("/game/predict", methods=["POST"])
@login_required
def submit_prediction():
    match_id = request.form.get("match_id")
    match = db.session.get(Match, int(match_id)) if match_id else None
    if not match:
        flash("Match not found.", "danger")
        return redirect(url_for("game_page"))

    options = fetch_match_prediction_options(match)
    winner = request.form.get("predicted_winner", "").strip()
    top_runs = request.form.get("predicted_top_runs", "").strip()
    top_wickets = request.form.get("predicted_top_wickets", "").strip()
    mom = request.form.get("predicted_mom", "").strip()

    if winner and winner not in options["winner_options"]:
        flash("Winner must be selected from open-match team options.", "danger")
        return redirect(url_for("game_page"))

    player_options = set(options["player_options"])
    for value, label in [(top_runs, "Top runs"), (top_wickets, "Top wickets"), (mom, "Player of the match")]:
        if value and value not in player_options:
            flash(f"{label} must be selected from open-match player options.", "danger")
            return redirect(url_for("game_page"))

    try:
        upsert_prediction(
            current_user().id,
            match,
            winner,
            top_runs,
            top_wickets,
            mom,
        )
    except ValueError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("game_page"))

    flash("Prediction saved.", "success")
    return redirect(url_for("game_page"))


@app.route("/leaderboard")
@login_required
def leaderboard_page():
    rows = leaderboard(limit=200)
    top_five = top_five_winners()
    show_debug = bool(current_user() and current_user().role == "admin")
    return render_template("leaderboard.html", rows=rows, top_five=top_five, show_debug=show_debug)


@app.route("/api/leaderboard")
@login_required
def leaderboard_api():
    rows = leaderboard(limit=200)
    payload = [
        {
            "user_id": r.id,
            "username": r.username,
            "name": (f"{(r.first_name or '').strip()} {(r.last_name or '').strip()}").strip() or r.username,
            "total_points": round(float(r.total_points or 0), 2),
            "prediction_count": int(r.prediction_count),
        }
        for r in rows
    ]
    return jsonify(payload)


def start_background_jobs():
    global _jobs_started
    if _jobs_started:
        return
    _jobs_started = True

    def _loop():
        while True:
            try:
                with app.app_context():
                    sync_ipl_matches()
                    score_predictions_for_completed_matches()
            except Exception as exc:
                app.logger.warning("Background sync loop failed: %s", exc)
            time.sleep(600)

    worker = threading.Thread(target=_loop, daemon=True)
    worker.start()


with app.app_context():
    if app.config.get("SECRET_KEY") == "dev-secret-change-me":
        app.logger.warning("Using default SECRET_KEY; set SECRET_KEY environment variable for production.")
    db.create_all()
    ensure_user_columns()
    ensure_match_columns()
    bootstrap_admin()


if __name__ == "__main__":
    start_background_jobs()
    app.run(
        host=app.config.get("HOST", "127.0.0.1"),
        port=int(app.config.get("PORT", 5000)),
        debug=bool(app.config.get("DEBUG", False)),
    )
