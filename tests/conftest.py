import importlib
import os
from datetime import datetime, timedelta, timezone

import pytest


@pytest.fixture(scope="session")
def app(tmp_path_factory):
    db_dir = tmp_path_factory.mktemp("db")
    db_path = db_dir / "test_cricket_game.db"
    mail_path = db_dir / "test_sent_emails.log"

    os.environ["DATABASE_URL"] = f"sqlite:///{db_path}"
    os.environ["APP_BASE_URL"] = "http://localhost"
    os.environ["SECRET_KEY"] = "test-secret-key"
    os.environ["PASSWORD_RESET_SALT"] = "test-reset-salt"
    os.environ["MAIL_OUTBOX_FILE"] = str(mail_path)
    os.environ["MAINTENANCE_ENABLED"] = "false"

    import main as main_module

    # Reload so env-backed config is applied to the app for tests.
    main_module = importlib.reload(main_module)
    app_obj = main_module.app
    app_obj.config["MAINTENANCE_ENABLED"] = False
    app_obj.config["MAINTENANCE_START_IST"] = "01:30"
    app_obj.config["MAINTENANCE_END_IST"] = "05:30"

    with app_obj.app_context():
        from extensions import db

        db.drop_all()
        db.create_all()
        main_module.ensure_user_columns()
        main_module.ensure_match_columns()

    return app_obj


@pytest.fixture()
def db(app):
    with app.app_context():
        from extensions import db as db_obj

        for table in reversed(db_obj.metadata.sorted_tables):
            db_obj.session.execute(table.delete())
        db_obj.session.commit()

        yield db_obj

        db_obj.session.rollback()
        for table in reversed(db_obj.metadata.sorted_tables):
            db_obj.session.execute(table.delete())
        db_obj.session.commit()


@pytest.fixture(autouse=True)
def reset_runtime_state(app):
    import game_service

    # Reset throttling state so tests remain independent and deterministic.
    game_service._last_full_sync_at = None
    game_service._last_live_sync_at = None
    game_service._last_winner_sync_at = None

    # Clear cached Cricbuzz-derived option/player lookups between tests.
    game_service._fetch_team_players_from_team_page.cache_clear()
    game_service._fetch_match_prediction_options_by_external_id.cache_clear()

    # Keep test email artifacts isolated and clean for each test.
    outbox_path = app.config.get("MAIL_OUTBOX_FILE")
    if outbox_path:
        with open(outbox_path, "w", encoding="utf-8"):
            pass

    # Avoid config leakage from tests that enable maintenance mode.
    app.config["MAINTENANCE_ENABLED"] = False
    app.config["MAINTENANCE_START_IST"] = "01:30"
    app.config["MAINTENANCE_END_IST"] = "05:30"

    yield


@pytest.fixture()
def users(db):
    from auth_service import hash_password
    from models import User

    admin = User(
        username="admin_test",
        email="admin_test@local",
        first_name="Admin",
        last_name="Tester",
        password_hash=hash_password("pass12345"),
        role="admin",
        must_reset_password=False,
        is_active=True,
        is_archived=False,
        created_at=datetime.now(timezone.utc),
    )
    employees = []
    for idx in range(1, 6):
        emp = User(
            username=f"emp{idx}",
            email=f"emp{idx}@local",
            first_name="Emp",
            last_name=str(idx),
            password_hash=hash_password("pass12345"),
            role="employee",
            must_reset_password=False,
            is_active=True,
            is_archived=False,
            created_at=datetime.now(timezone.utc),
        )
        employees.append(emp)

    db.session.add(admin)
    db.session.add_all(employees)
    db.session.commit()

    return {"admin": admin, "employees": employees}


@pytest.fixture()
def matches(db):
    from models import Match, MatchResult

    now = datetime.now(timezone.utc)

    open_match = Match(
        external_id="open-1",
        series_name="IPL 2026",
        match_desc="Open Match",
        team1="Mumbai Indians",
        team2="Chennai Super Kings",
        venue="Mumbai",
        start_time=now + timedelta(hours=1),
        status="upcoming",
        status_text="Preview",
        is_ipl=True,
    )

    closed_match = Match(
        external_id="closed-1",
        series_name="IPL 2026",
        match_desc="Completed Match",
        team1="Delhi Capitals",
        team2="Lucknow Super Giants",
        venue="Delhi",
        start_time=now - timedelta(hours=5),
        status="completed",
        status_text="Delhi Capitals won by 10 runs",
        winner_team="Delhi Capitals",
        is_ipl=True,
    )

    full_result_match = Match(
        external_id="completed-full-1",
        series_name="IPL 2026",
        match_desc="Completed Full Result",
        team1="Kolkata Knight Riders",
        team2="Sunrisers Hyderabad",
        venue="Kolkata",
        start_time=now - timedelta(hours=8),
        status="completed",
        status_text="Kolkata Knight Riders won",
        winner_team="Kolkata Knight Riders",
        is_ipl=True,
    )

    db.session.add_all([open_match, closed_match, full_result_match])
    db.session.flush()

    result = MatchResult(
        match_id=full_result_match.id,
        winner="Kolkata Knight Riders",
        top_runs="Rinku Singh",
        top_wickets="Varun Chakaravarthy",
        man_of_match="Rinku Singh",
        is_finalized=True,
    )
    db.session.add(result)
    db.session.commit()

    return {
        "open": open_match,
        "closed": closed_match,
        "full_result": full_result_match,
    }


@pytest.fixture()
def client(app, db, monkeypatch):
    # Prevent tests from making network calls via dashboard/game routes.
    import main as main_module

    monkeypatch.setattr(main_module, "sync_ipl_matches", lambda: 0)

    return app.test_client()


def login_as(client, user):
    with client.session_transaction() as sess:
        sess["user_id"] = user.id
