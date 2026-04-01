def test_health_not_blocked_during_maintenance(client, app):
    app.config["MAINTENANCE_ENABLED"] = True
    app.config["MAINTENANCE_START_IST"] = "00:00"
    app.config["MAINTENANCE_END_IST"] = "23:59"

    response = client.get("/health")

    assert response.status_code == 200
    assert response.is_json


def test_api_routes_return_503_during_maintenance(client, app):
    app.config["MAINTENANCE_ENABLED"] = True
    app.config["MAINTENANCE_START_IST"] = "00:00"
    app.config["MAINTENANCE_END_IST"] = "23:59"

    response = client.get("/api/leaderboard")

    assert response.status_code == 503
    assert response.is_json
    assert "Maintenance window active" in response.get_json()["error"]


def test_web_routes_render_maintenance_page(client, app):
    app.config["MAINTENANCE_ENABLED"] = True
    app.config["MAINTENANCE_START_IST"] = "00:00"
    app.config["MAINTENANCE_END_IST"] = "23:59"

    response = client.get("/", follow_redirects=True)

    assert response.status_code == 503
    assert "Scheduled Maintenance" in response.get_data(as_text=True)
