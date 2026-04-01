from datetime import timedelta


def _reset_sync_state(game_service):
    game_service._last_full_sync_at = None
    game_service._last_live_sync_at = None
    game_service._last_winner_sync_at = None


def test_sync_throttles_repeated_calls(db, app, monkeypatch):
    import game_service

    _reset_sync_state(game_service)

    app.config["IPL_FULL_SYNC_INTERVAL_SECONDS"] = 3600
    app.config["IPL_LIVE_SYNC_INTERVAL_SECONDS"] = 3600
    app.config["IPL_WINNER_SYNC_INTERVAL_SECONDS"] = 3600

    calls = {"full": 0, "schedule": 0, "live": 0, "winner": 0, "commit": 0}

    monkeypatch.setattr(game_service, "_sync_ipl_series_matches_full", lambda: calls.__setitem__("full", calls["full"] + 1) or 2)
    monkeypatch.setattr(game_service, "_sync_schedule_matches", lambda: calls.__setitem__("schedule", calls["schedule"] + 1) or 3)
    monkeypatch.setattr(game_service, "_sync_live_statuses", lambda: calls.__setitem__("live", calls["live"] + 1) or None)
    monkeypatch.setattr(game_service, "_backfill_completed_winners", lambda: calls.__setitem__("winner", calls["winner"] + 1) or None)
    monkeypatch.setattr(game_service.db.session, "commit", lambda: calls.__setitem__("commit", calls["commit"] + 1) or None)

    first = game_service.sync_ipl_matches()
    second = game_service.sync_ipl_matches()

    assert first == 5
    assert second == 0
    assert calls["full"] == 1
    assert calls["schedule"] == 1
    assert calls["live"] == 1
    assert calls["winner"] == 1
    assert calls["commit"] == 1


def test_sync_force_true_bypasses_intervals(db, app, monkeypatch):
    import game_service

    _reset_sync_state(game_service)

    app.config["IPL_FULL_SYNC_INTERVAL_SECONDS"] = 3600
    app.config["IPL_LIVE_SYNC_INTERVAL_SECONDS"] = 3600
    app.config["IPL_WINNER_SYNC_INTERVAL_SECONDS"] = 3600

    calls = {"full": 0, "schedule": 0, "live": 0, "winner": 0, "commit": 0}

    monkeypatch.setattr(game_service, "_sync_ipl_series_matches_full", lambda: calls.__setitem__("full", calls["full"] + 1) or 1)
    monkeypatch.setattr(game_service, "_sync_schedule_matches", lambda: calls.__setitem__("schedule", calls["schedule"] + 1) or 1)
    monkeypatch.setattr(game_service, "_sync_live_statuses", lambda: calls.__setitem__("live", calls["live"] + 1) or None)
    monkeypatch.setattr(game_service, "_backfill_completed_winners", lambda: calls.__setitem__("winner", calls["winner"] + 1) or None)
    monkeypatch.setattr(game_service.db.session, "commit", lambda: calls.__setitem__("commit", calls["commit"] + 1) or None)

    first = game_service.sync_ipl_matches()
    forced = game_service.sync_ipl_matches(force=True)

    assert first == 2
    assert forced == 2
    assert calls["full"] == 2
    assert calls["schedule"] == 2
    assert calls["live"] == 2
    assert calls["winner"] == 2
    assert calls["commit"] == 2


def test_sync_can_run_live_bucket_without_full_refresh(db, app, monkeypatch):
    import game_service

    _reset_sync_state(game_service)

    app.config["IPL_FULL_SYNC_INTERVAL_SECONDS"] = 3600
    app.config["IPL_LIVE_SYNC_INTERVAL_SECONDS"] = 60
    app.config["IPL_WINNER_SYNC_INTERVAL_SECONDS"] = 3600

    calls = {"full": 0, "schedule": 0, "live": 0, "winner": 0, "commit": 0}

    monkeypatch.setattr(game_service, "_sync_ipl_series_matches_full", lambda: calls.__setitem__("full", calls["full"] + 1) or 0)
    monkeypatch.setattr(game_service, "_sync_schedule_matches", lambda: calls.__setitem__("schedule", calls["schedule"] + 1) or 0)
    monkeypatch.setattr(game_service, "_sync_live_statuses", lambda: calls.__setitem__("live", calls["live"] + 1) or None)
    monkeypatch.setattr(game_service, "_backfill_completed_winners", lambda: calls.__setitem__("winner", calls["winner"] + 1) or None)
    monkeypatch.setattr(game_service.db.session, "commit", lambda: calls.__setitem__("commit", calls["commit"] + 1) or None)

    game_service.sync_ipl_matches()

    # Simulate live bucket becoming due while full/winner are still within interval.
    game_service._last_live_sync_at = game_service._last_live_sync_at - timedelta(seconds=61)

    created = game_service.sync_ipl_matches()

    assert created == 0
    assert calls["full"] == 1
    assert calls["schedule"] == 1
    assert calls["live"] == 2
    assert calls["winner"] == 1
    assert calls["commit"] == 2
