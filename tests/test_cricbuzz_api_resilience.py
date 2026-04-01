import types


class DummyResponse:
    def __init__(self, text):
        self.text = text

    def raise_for_status(self):
        return None


def _sample_profile_html():
    return """
    <div id="playerProfile">
      <div class="cb-col cb-col-100 cb-bg-white">
        <h1 class="cb-font-40">Virat Kohli</h1>
        <h3 class="cb-font-18 text-gray">India</h3>
        <img src="https://img.example/virat.jpg" />
      </div>
    </div>
    <div class="cb-col cb-col-60 cb-lst-itm-sm">Born</div>
    <div class="cb-col cb-col-60 cb-lst-itm-sm">Age</div>
    <div class="cb-col cb-col-60 cb-lst-itm-sm">Batter</div>
    <div class="cb-col cb-col-25 cb-plyr-rank text-right">1</div>
    <div class="cb-col cb-col-25 cb-plyr-rank text-right">2</div>
    <div class="cb-col cb-col-25 cb-plyr-rank text-right">3</div>
    <div class="cb-col cb-col-25 cb-plyr-rank text-right">4</div>
    <div class="cb-col cb-col-25 cb-plyr-rank text-right">5</div>
    <div class="cb-col cb-col-25 cb-plyr-rank text-right">6</div>
    <div class="cb-plyr-tbl">
      <tbody>
        <tr>
          <td>test</td><td>10</td><td>x</td><td>500</td><td>x</td><td>200</td><td>50</td><td>60</td><td>x</td><td>x</td><td>x</td><td>3</td><td>2</td>
        </tr>
      </tbody>
    </div>
    <div class="cb-plyr-tbl">
      <tbody>
        <tr>
          <td>test</td><td>10</td><td>x</td><td>240</td><td>180</td><td>8</td><td>x</td><td>3.4</td><td>x</td><td>4/30</td><td>x</td><td>1</td>
        </tr>
      </tbody>
    </div>
    """


def test_schedule_endpoint_returns_empty_on_cricbuzz_failure(client, monkeypatch):
    import main

    monkeypatch.setattr(main, "_get_text", lambda _url: (_ for _ in ()).throw(RuntimeError("boom")))

    response = client.get("/schedule")

    assert response.status_code == 200
    assert response.is_json
    assert response.get_json() == []


def test_schedule_endpoint_parses_legacy_html(client, monkeypatch):
    import main

    source = """
    <div class="cb-col-100 cb-col">
      <div class="cb-lv-grn-strip text-bold">Apr 12</div>
      <div class="cb-col-100 cb-col">India vs Australia, 1st ODI</div>
    </div>
    """
    monkeypatch.setattr(main, "_get_text", lambda _url: source)

    response = client.get("/schedule")

    assert response.status_code == 200
    payload = response.get_json()
    assert isinstance(payload, list)
    assert len(payload) == 1
    assert "Apr 12" in payload[0]


def test_schedule_endpoint_parses_embedded_json_when_html_changes(client, monkeypatch):
    import main

    source = r'prefix \"matchScheduleMap\":[{\"scheduleAdWrapper\":{\"date\":\"Apr 15\",\"matchScheduleList\":[{\"seriesName\":\"IPL\",\"matchInfo\":[{\"team1\":{\"teamName\":\"Mumbai Indians\"},\"team2\":{\"teamName\":\"Chennai Super Kings\"},\"matchDesc\":\"T20\"}]}]}}],\"startDt\" suffix'
    monkeypatch.setattr(main, "_get_text", lambda _url: source)

    response = client.get("/schedule")

    assert response.status_code == 200
    payload = response.get_json()
    assert isinstance(payload, list)
    assert len(payload) == 1
    assert "Mumbai Indians vs Chennai Super Kings" in payload[0]


def test_live_endpoint_parses_embedded_json_when_cards_missing(client, monkeypatch):
    import main

    source = r'prefix \"matches\":[{\"match\":{\"matchInfo\":{\"team1\":{\"teamSName\":\"MI\"},\"team2\":{\"teamSName\":\"CSK\"},\"status\":\"MI won by 10 runs\"},\"matchScore\":{\"team1Score\":{\"inngs1\":{\"runs\":180,\"wickets\":5,\"overs\":\"20\"}},\"team2Score\":{\"inngs1\":{\"runs\":170,\"wickets\":8,\"overs\":\"20\"}}}}}],\"responseLastUpdated\"'
    monkeypatch.setattr(main, "_get_text", lambda _url: source)

    response = client.get("/live")

    assert response.status_code == 200
    payload = response.get_json()
    assert isinstance(payload, list)
    assert len(payload) == 1
    assert "MI 180/5 (20) vs CSK 170/8 (20)" in payload[0]


def test_player_endpoint_handles_search_and_profile_parse(client, monkeypatch):
    import main

    monkeypatch.setattr(main, "search", lambda _query, num_results=5: ["https://www.cricbuzz.com/profiles/1413/virat-kohli"])
    monkeypatch.setattr(main, "requests", types.SimpleNamespace(get=lambda *args, **kwargs: DummyResponse(_sample_profile_html())))

    response = client.get("/players/Virat Kohli")

    assert response.status_code == 200
    assert response.is_json
    payload = response.get_json()
    assert payload["name"] == "Virat Kohli"
    assert payload["country"] == "India"
    assert payload["role"] == "Batter"
    assert payload["batting_stats"]["test"]["runs"] == "500"


def test_player_endpoint_returns_error_if_no_profile_link(client, monkeypatch):
    import main

    monkeypatch.setattr(main, "search", lambda _query, num_results=5: ["https://example.com/not-cricbuzz"])

    response = client.get("/players/unknown")

    assert response.status_code == 200
    assert response.is_json
    assert response.get_json()["error"] == "No player profile found"
