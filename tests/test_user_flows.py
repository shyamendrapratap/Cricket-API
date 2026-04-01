from conftest import login_as
from datetime import datetime, timedelta, timezone


def test_login_employee_redirects_to_game(client, users):
    response = client.post(
        "/login",
        data={"login_id": "emp1", "password": "pass12345"},
        follow_redirects=False,
    )

    assert response.status_code == 302
    assert response.headers["Location"].endswith("/game")


def test_login_admin_redirects_to_admin_panel(client, users):
    response = client.post(
        "/login",
        data={"login_id": "admin_test", "password": "pass12345"},
        follow_redirects=False,
    )

    assert response.status_code == 302
    assert response.headers["Location"].endswith("/admin")


def test_employee_cannot_access_admin_panel(client, users):
    employee = users["employees"][0]
    login_as(client, employee)

    response = client.get("/admin", follow_redirects=False)
    assert response.status_code == 302


def test_admin_can_access_admin_panel(client, users):
    admin = users["admin"]
    login_as(client, admin)

    response = client.get("/admin", follow_redirects=False)
    assert response.status_code == 200


def test_admin_can_create_employee(client, db, users):
    from models import User

    admin = users["admin"]
    login_as(client, admin)

    response = client.post(
        "/admin/employees",
        data={"username": "new_emp", "first_name": "New", "last_name": "Employee"},
        follow_redirects=True,
    )

    assert response.status_code == 200
    created = User.query.filter_by(username="new_emp").first()
    assert created is not None
    assert created.role == "employee"


def test_dashboard_and_leaderboard_access_for_employee(client, users):
    employee = users["employees"][0]
    login_as(client, employee)

    dashboard_response = client.get("/dashboard")
    leaderboard_response = client.get("/leaderboard")

    assert dashboard_response.status_code == 200
    assert leaderboard_response.status_code == 200


def test_employee_cannot_create_employee_via_admin_route(client, users):
    employee = users["employees"][0]
    login_as(client, employee)

    response = client.post(
        "/admin/employees",
        data={"username": "blocked_emp", "first_name": "Blocked", "last_name": "User"},
        follow_redirects=False,
    )

    assert response.status_code == 302
    assert response.headers["Location"].endswith("/dashboard")


def test_admin_archive_and_recover_employee_updates_status(client, db, users):
    from models import User

    admin = users["admin"]
    target = users["employees"][2]
    login_as(client, admin)

    archive_response = client.post(f"/admin/employees/{target.id}/archive", follow_redirects=True)
    assert archive_response.status_code == 200

    archived = db.session.get(User, target.id)
    assert archived.is_archived is True
    assert archived.is_active is False
    assert archived.archived_at is not None

    recover_response = client.post(f"/admin/employees/{target.id}/recover", follow_redirects=True)
    assert recover_response.status_code == 200

    recovered = db.session.get(User, target.id)
    assert recovered.is_archived is False
    assert recovered.is_active is True
    assert recovered.archived_at is None


def test_admin_delete_rejects_unarchived_employee(client, db, users):
    from models import User

    admin = users["admin"]
    target = users["employees"][3]
    login_as(client, admin)

    response = client.post(f"/admin/employees/{target.id}/delete", follow_redirects=True)
    assert response.status_code == 200

    still_exists = db.session.get(User, target.id)
    assert still_exists is not None


def test_admin_can_delete_after_archive_grace_period(client, db, users):
    from models import User

    admin = users["admin"]
    target = users["employees"][4]
    login_as(client, admin)

    archive_response = client.post(f"/admin/employees/{target.id}/archive", follow_redirects=True)
    assert archive_response.status_code == 200

    archived = db.session.get(User, target.id)
    archived.archived_at = datetime.now(timezone.utc) - timedelta(hours=3)
    db.session.commit()

    delete_response = client.post(f"/admin/employees/{target.id}/delete", follow_redirects=True)
    assert delete_response.status_code == 200

    deleted = db.session.get(User, target.id)
    assert deleted is None
