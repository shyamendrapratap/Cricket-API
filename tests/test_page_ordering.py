from datetime import datetime, timedelta, timezone

from conftest import login_as


def _assert_text_order(page_text, first_text, second_text):
    first_index = page_text.find(first_text)
    second_index = page_text.find(second_text)
    assert first_index != -1
    assert second_index != -1
    assert first_index < second_index


def test_game_page_open_prediction_match_shows_first(client, db, users, matches):
    from models import Match

    employee = users["employees"][0]
    login_as(client, employee)

    # Future match that is not yet open for prediction (starts > 19.5h away).
    future_not_open = Match(
        external_id="future-not-open-1",
        series_name="IPL 2026",
        match_desc="Future Not Open",
        team1="Rajasthan Royals",
        team2="Punjab Kings",
        venue="Jaipur",
        start_time=datetime.now(timezone.utc) + timedelta(hours=30),
        status="upcoming",
        status_text="Preview",
        is_ipl=True,
    )
    db.session.add(future_not_open)
    db.session.commit()

    response = client.get("/game")
    assert response.status_code == 200

    page_text = response.get_data(as_text=True)
    _assert_text_order(
        page_text,
        "Mumbai Indians vs Chennai Super Kings",
        "Rajasthan Royals vs Punjab Kings",
    )


def test_dashboard_open_prediction_match_shows_first(client, db, users, matches):
    from models import Match

    employee = users["employees"][0]
    login_as(client, employee)

    future_not_open = Match(
        external_id="future-not-open-2",
        series_name="IPL 2026",
        match_desc="Future Not Open",
        team1="Rajasthan Royals",
        team2="Punjab Kings",
        venue="Jaipur",
        start_time=datetime.now(timezone.utc) + timedelta(hours=30),
        status="upcoming",
        status_text="Preview",
        is_ipl=True,
    )
    db.session.add(future_not_open)
    db.session.commit()

    response = client.get("/dashboard")
    assert response.status_code == 200

    page_text = response.get_data(as_text=True)
    _assert_text_order(
        page_text,
        "Mumbai Indians vs Chennai Super Kings",
        "Rajasthan Royals vs Punjab Kings",
    )


def test_game_page_non_open_matches_use_reverse_chronological_order(client, db, users, matches):
    from models import Match

    employee = users["employees"][0]
    login_as(client, employee)

    newer_not_open = Match(
        external_id="future-not-open-newer",
        series_name="IPL 2026",
        match_desc="Future Not Open Newer",
        team1="Delhi Capitals",
        team2="Sunrisers Hyderabad",
        venue="Delhi",
        start_time=datetime.now(timezone.utc) + timedelta(hours=35),
        status="upcoming",
        status_text="Preview",
        is_ipl=True,
    )
    older_not_open = Match(
        external_id="future-not-open-older",
        series_name="IPL 2026",
        match_desc="Future Not Open Older",
        team1="Kolkata Knight Riders",
        team2="Gujarat Titans",
        venue="Kolkata",
        start_time=datetime.now(timezone.utc) + timedelta(hours=30),
        status="upcoming",
        status_text="Preview",
        is_ipl=True,
    )
    db.session.add_all([newer_not_open, older_not_open])
    db.session.commit()

    response = client.get("/game")
    assert response.status_code == 200

    page_text = response.get_data(as_text=True)
    _assert_text_order(
        page_text,
        "Delhi Capitals vs Sunrisers Hyderabad",
        "Kolkata Knight Riders vs Gujarat Titans",
    )
