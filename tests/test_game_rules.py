from datetime import datetime, timedelta, timezone

from conftest import login_as


def test_open_match_accepts_valid_prediction(client, db, users, matches):
    from models import Prediction

    employee = users["employees"][0]
    login_as(client, employee)

    response = client.post(
        "/game/predict",
        data={
            "match_id": str(matches["open"].id),
            "predicted_winner": matches["open"].team1,
            "predicted_top_runs": "",
            "predicted_top_wickets": "",
            "predicted_mom": "",
        },
        follow_redirects=True,
    )

    assert response.status_code == 200
    pred = Prediction.query.filter_by(user_id=employee.id, match_id=matches["open"].id).first()
    assert pred is not None


def test_closed_match_rejects_prediction_submission(client, db, users, matches):
    from models import Prediction

    employee = users["employees"][0]
    login_as(client, employee)

    response = client.post(
        "/game/predict",
        data={
            "match_id": str(matches["closed"].id),
            "predicted_winner": matches["closed"].team1,
            "predicted_top_runs": "",
            "predicted_top_wickets": "",
            "predicted_mom": "",
        },
        follow_redirects=True,
    )

    assert response.status_code == 200
    pred = Prediction.query.filter_by(user_id=employee.id, match_id=matches["closed"].id).first()
    assert pred is None


def test_winner_validation_rejects_non_match_team(client, db, users, matches):
    from models import Prediction

    employee = users["employees"][1]
    login_as(client, employee)

    response = client.post(
        "/game/predict",
        data={
            "match_id": str(matches["open"].id),
            "predicted_winner": "Invalid Team",
            "predicted_top_runs": "",
            "predicted_top_wickets": "",
            "predicted_mom": "",
        },
        follow_redirects=True,
    )

    assert response.status_code == 200
    pred = Prediction.query.filter_by(user_id=employee.id, match_id=matches["open"].id).first()
    assert pred is None


def test_bonus_points_respect_submission_time(db, users, matches):
    from models import Prediction
    from game_service import score_predictions_for_completed_matches

    employee_early = users["employees"][0]
    employee_late = users["employees"][1]
    match = matches["full_result"]

    deadline = match.start_time + timedelta(minutes=30)
    early_time = deadline - timedelta(hours=8, minutes=1)
    late_time = deadline - timedelta(hours=1, minutes=59)

    p1 = Prediction(
        user_id=employee_early.id,
        match_id=match.id,
        predicted_winner="Kolkata Knight Riders",
        predicted_top_runs="Rinku Singh",
        predicted_top_wickets="Varun Chakaravarthy",
        predicted_mom="Rinku Singh",
        created_at=early_time,
        points=0,
    )
    p2 = Prediction(
        user_id=employee_late.id,
        match_id=match.id,
        predicted_winner="Kolkata Knight Riders",
        predicted_top_runs="Rinku Singh",
        predicted_top_wickets="Varun Chakaravarthy",
        predicted_mom="Rinku Singh",
        created_at=late_time,
        points=0,
    )
    db.session.add_all([p1, p2])
    db.session.commit()

    score_predictions_for_completed_matches()
    db.session.refresh(p1)
    db.session.refresh(p2)

    assert p1.points > p2.points


def test_tiebreak_orders_equal_points_for_five_users(db, users, matches):
    from models import Prediction
    from game_service import leaderboard

    match = matches["closed"]
    employees = users["employees"]
    deadline = match.start_time + timedelta(minutes=30)

    predictions = []
    for idx, employee in enumerate(employees):
        created_at = deadline - timedelta(minutes=idx + 1)
        pred = Prediction(
            user_id=employee.id,
            match_id=match.id,
            predicted_winner=match.winner_team,
            predicted_top_runs="X",
            predicted_top_wickets="Y",
            predicted_mom="Z",
            created_at=created_at,
            points=10.0,
        )
        predictions.append(pred)

    db.session.add_all(predictions)
    db.session.commit()

    rows = leaderboard(limit=10)
    only_employees = [r for r in rows if r.username.startswith("emp")]

    assert len(only_employees) >= 5

    usernames = [r.username for r in only_employees[:5]]
    assert usernames[0] == "emp5"
    assert usernames[1] == "emp4"
