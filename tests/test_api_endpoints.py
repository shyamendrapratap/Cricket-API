from datetime import datetime, timedelta, timezone

from conftest import login_as


def test_health_endpoint_returns_ok(client):
    response = client.get("/health")

    assert response.status_code == 200
    assert response.is_json
    assert response.get_json() == {"status": "ok"}


def test_api_leaderboard_requires_login(client):
    response = client.get("/api/leaderboard", follow_redirects=False)

    assert response.status_code == 302
    assert "/login" in response.headers["Location"]


def test_api_leaderboard_returns_sorted_payload_for_employee(client, db, users, matches):
    from models import Prediction

    emp1 = users["employees"][0]
    emp2 = users["employees"][1]
    match = matches["closed"]

    db.session.add_all(
        [
            Prediction(
                user_id=emp1.id,
                match_id=match.id,
                predicted_winner=match.team1,
                predicted_top_runs="",
                predicted_top_wickets="",
                predicted_mom="",
                points=8.5,
                created_at=datetime.now(timezone.utc) - timedelta(minutes=5),
            ),
            Prediction(
                user_id=emp2.id,
                match_id=match.id,
                predicted_winner=match.team1,
                predicted_top_runs="",
                predicted_top_wickets="",
                predicted_mom="",
                points=12.25,
                created_at=datetime.now(timezone.utc) - timedelta(minutes=4),
            ),
        ]
    )
    db.session.commit()

    login_as(client, emp1)
    response = client.get("/api/leaderboard")

    assert response.status_code == 200
    assert response.is_json

    payload = response.get_json()
    assert isinstance(payload, list)
    assert len(payload) >= 2

    first = payload[0]
    assert set(first.keys()) == {"user_id", "username", "name", "total_points", "prediction_count"}
    assert payload[0]["username"] == "emp2"
    assert isinstance(payload[0]["total_points"], float)


def test_game_and_schedule_pages_render_for_employee(client, users):
    employee = users["employees"][0]
    login_as(client, employee)

    game_response = client.get("/game")
    schedule_response = client.get("/ipl-schedule")

    assert game_response.status_code == 200
    assert schedule_response.status_code == 200
