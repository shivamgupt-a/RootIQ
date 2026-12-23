"""The REST boundary must preserve the clock and keep evaluation data private."""

import json
from copy import deepcopy

import pytest
from fastapi.testclient import TestClient

from rootiq.api import EXAMPLE, MAX_BODY, analysis_app, create_app
from rootiq.api.schemas import Telemetry
from rootiq.replay import replay

ID = EXAMPLE["incident_id"]
BASE = f"/v1/recordings/{ID}"
ALERT = BASE + "/alerts/A001"


@pytest.fixture
def archive():
    run = replay(ID, Telemetry(**EXAMPLE).frame())
    run["metrics_sha256"] = "0" * 64
    return {
        "schema_version": 1,
        "scope": "development",
        "protocol": {
            "reference_s": 240,
            "bin_s": 5,
            "support_s": 30,
            "cooldown_s": 60,
            "diagnosis_window_s": 180,
            "threshold": 12,
            "minimum_reference_bins": 24,
            "minimum_coverage": 0.8,
            "relative_floor": 0.05,
        },
        "runs": [run],
    }


@pytest.fixture
def client(tmp_path, archive):
    path = tmp_path / "replay.json"
    path.write_text(json.dumps(archive), encoding="utf-8")
    with TestClient(create_app(path)) as client:
        yield client


def test_catalog_and_responses_match_blind_replay(client, archive):
    assert client.get("/health").json() == {"status": "ok", "recordings": 1}
    assert client.get("/v1/recordings").json() == [
        {"incident_id": ID, "duration_s": 420, "metrics": 1}
    ]
    expected = archive["runs"][0]
    actual = client.get(BASE + "/replay").json()
    assert actual == {k: v for k, v in expected.items() if k != "metrics_sha256"}
    assert client.get(ALERT + "/diagnosis").json() == expected["events"][1]
    assert client.get(ALERT + "/rankings").json() == expected["events"][1]["result"]["services"]
    assert client.get("/docs").status_code == 200
    schema = client.get("/openapi.json").json()
    assert "/v1/recordings/{incident_id}/alerts/{alert_id}/rankings" in schema["paths"]
    assert "post" in schema["paths"]["/v1/replay"]


@pytest.mark.parametrize("second", [0, 269, 270, 419, 420])
def test_replay_clock_is_consistent_on_all_routes(client, second):
    params = {"through_s": second}
    prefix = client.get(BASE + "/replay", params=params).json()
    assert prefix["duration_s"] == second
    assert all(e["second"] <= second for e in prefix["checks"] + prefix["events"])
    alerts = client.get(BASE + "/alerts", params=params).json()
    assert len(alerts) == int(second >= 270)
    assert all("result" not in entry for entry in alerts)
    expected = 404 if second < 270 else 409 if second < 420 else 200
    for path in ["/diagnosis", "/rankings"]:
        assert client.get(ALERT + path, params=params).status_code == expected
    # Reading an earlier prefix cannot mutate a later client's snapshot.
    assert len(client.get(BASE + "/replay").json()["events"]) == 2


def test_unknown_ids_and_bad_clocks(client):
    assert client.get(BASE + "/replay?through=5").status_code == 422
    assert client.get(BASE + "/replay?through_s=1&through_s=420").status_code == 422
    assert client.get(BASE.replace(ID, "inc_" + "a" * 32) + "/alerts").status_code == 404
    assert client.get(BASE.replace(ID, "private") + "/alerts").status_code == 422
    assert client.get(ALERT.replace("A001", "A009") + "/diagnosis").status_code == 404
    for value in ("-1", "421", "NaN"):
        assert client.get(BASE + "/alerts", params={"through_s": value}).status_code == 422


def test_new_metrics_are_analyzed_without_being_saved():
    with TestClient(analysis_app()) as client:
        assert client.get("/v1/recordings").json() == []
        auto = client.post("/v1/replay", json=EXAMPLE).json()
        known = client.post("/v1/diagnose", json={**EXAMPLE, "onset_s": 240}).json()
        alert, event = auto["events"]
        assert (alert["second"], event["second"]) == (270, 420)
        assert event["result"]["leaders"] == known["leaders"] == ["cart"]
        assert event["result"]["evidence"] == known["evidence"]
        assert client.get(BASE + "/replay").status_code == 404
        assert client.get("/v1/recordings").json() == []


def test_optional_dashboard_only_serves_built_assets(tmp_path, monkeypatch):
    build = tmp_path / "dist"
    monkeypatch.setattr("rootiq.api.DASHBOARD", build)
    with TestClient(analysis_app()) as api:
        assert api.get("/").status_code == 404
        assert api.get("/health").status_code == 200
    assets = build / "assets"
    assets.mkdir(parents=True)
    (build / "index.html").write_text("<title>RootIQ</title>")
    (assets / "app.js").write_text("/* app */")
    (build / "other.txt").write_text("private")
    with TestClient(analysis_app()) as api:
        page = api.get("/")
        assert page.text == "<title>RootIQ</title>"
        assert page.headers["cache-control"] == "no-cache"
        assert api.get("/assets/app.js").text == "/* app */"
        assert api.get("/other.txt").status_code == 404
        assert api.get("/assets/%2e%2e/other.txt").status_code == 404
        assert api.get("/reports/generated/replay/replay.json").status_code == 404
        assert api.get("/v1/recordings").json() == []


def test_missing_values_remain_missing_and_coverage_is_checked(client):
    payload = {"incident_id": ID, "metrics": {"shop_cpu": [None] * 361}, "onset_s": 180}
    result = client.post("/v1/diagnose", json=payload).json()
    assert result["outcome"] == "abstained"
    assert result["services"][0]["score"] is None
    for onset in (179, 181, True, "180"):
        assert client.post("/v1/diagnose", json={**payload, "onset_s": onset}).status_code == 422


@pytest.mark.parametrize(
    "bad",
    [
        {"metrics": {}},
        {"metrics": {"a_cpu": [1, 2], "b_cpu": [1]}},
        {"metrics": {"a_cpu": [True]}},
        {"metrics": {"a_cpu": ["secret"]}},
        {"metrics": {"a_cpu": [1] * 4202}},
        {"metrics": {"unknown": [1]}},
        {"metrics": {"../secret_cpu": [1]}},
        {"root_cause_service": "secret"},
        {"onset_s": 240},
        {"source_case": "secret"},
        {"metrics_path": "secret"},
    ],
)
def test_invalid_or_labelled_payloads_are_rejected_without_echo(client, bad):
    response = client.post("/v1/replay", json={**EXAMPLE, **bad})
    assert response.status_code == 422
    assert "secret" not in response.text


def test_oversized_and_nonfinite_requests(client):
    assert client.post("/v1/replay", content=b"x" * (MAX_BODY + 1)).status_code == 413
    text = '{"incident_id":"' + ID + '","metrics":{"api_cpu":[Infinity]}}'
    response = client.post("/v1/replay", content=text, headers={"Content-Type": "application/json"})
    assert response.status_code == 422


@pytest.mark.parametrize("corruption", ["label", "clock", "duplicate", "binding", "scope"])
def test_reject_invalid_archive_at_startup(archive, tmp_path, corruption):
    run = archive["runs"][0]
    report = run["events"][1]
    if corruption == "label":
        report["result"]["evidence"][0]["source_case"] = "secret"
    elif corruption == "clock":
        report["second"] -= 1
    elif corruption == "duplicate":
        archive["runs"].append(deepcopy(run))
    elif corruption == "binding":
        report["result"]["incident_id"] = "inc_" + "f" * 32
    else:
        archive["scope"] = "test"
    path = tmp_path / "replay.json"
    path.write_text(json.dumps(archive), encoding="utf-8")
    with pytest.raises(ValueError) as exc:
        create_app(path)
    assert "secret" not in str(exc.value)


@pytest.mark.parametrize(
    "corrupt",
    [
        lambda a, r, t, d: a["protocol"].update(bin_s=20),
        lambda a, r, t, d: r["checks"][0].update(confirmed=-1),
        lambda a, r, t, d: r["checks"][0].update(confirmed=0),
        lambda a, r, t, d: t.update(signals={}),
        lambda a, r, t, d: t["signals"]["cart_cpu"]["bin_medians"].pop(),
        lambda a, r, t, d: t["signals"]["cart_cpu"].update(direction="down"),
        lambda a, r, t, d: r["events"].clear(),
        lambda a, r, t, d: r["events"].pop(),
        lambda a, r, t, d: d.update(leaders=["wrong"]),
        lambda a, r, t, d: d["services"][0].update(rank=2),
        lambda a, r, t, d: d["services"][0].update(evidence_id="E404"),
        lambda a, r, t, d: d["evidence"][0].update(metric_score=0),
        lambda a, r, t, d: d["evidence"][0].update(before_samples=-1),
        lambda a, r, t, d: d["evidence"][0].update(after_samples=181),
        lambda a, r, t, d: d["evidence"][0].update(before_samples=1),
        lambda a, r, t, d: d["evidence"][0].update(before_median=None),
        lambda a, r, t, d: d["evidence"][0].update(change=-4),
        lambda a, r, t, d: d["evidence"][0].update(threshold=4),
        lambda a, r, t, d: d["evidence"][0].update(metric="shop_cpu"),
        lambda a, r, t, d: d["evidence"].append({**d["evidence"][0], "id": "E002"}),
        lambda a, r, t, d: d["services"][0].update(available_signals=0),
        lambda a, r, t, d: d.update(score_gap=0),
        lambda a, r, t, d: d.update(references=["E404"]),
        lambda a, r, t, d: d["next_checks"][0].update(references=["E404"]),
    ],
    ids=[
        "protocol",
        "counts",
        "unsupported",
        "empty",
        "bins",
        "direction",
        "lost-alert",
        "lost-diagnosis",
        "leader",
        "rank",
        "evidence",
        "score",
        "negative-count",
        "excess-count",
        "unsupported-score",
        "missing-median",
        "wrong-change",
        "threshold-boundary",
        "misattributed-metric",
        "repeated-metric",
        "signal-count",
        "invented-gap",
        "explanation-link",
        "action-link",
    ],
)
def test_archive_rejects_inconsistent_evidence(archive, tmp_path, corrupt):
    run = archive["runs"][0]
    alert, report = run["events"]
    corrupt(archive, run, alert, report["result"])
    path = tmp_path / "replay.json"
    path.write_text(json.dumps(archive), encoding="utf-8")
    with pytest.raises(ValueError, match="Cannot load"):
        create_app(path)


def test_archive_permits_pending_alerts_and_tied_leaders(archive):
    from rootiq.api.schemas import Archive

    run = archive["runs"][0]
    run["duration_s"] = 419
    run["checks"].pop()
    run["events"].pop()
    Archive.model_validate(archive)
    data = Telemetry(
        incident_id=ID, metrics={"a_cpu": [1] * 240 + [5] * 181, "b_cpu": [1] * 240 + [5] * 181}
    )
    run.update(replay(ID, data.frame()))
    result = Archive.model_validate(archive).runs[0].events[-1].result
    assert result.leaders == ["a", "b"]
    assert [s.rank for s in result.services] == [2, 2]


def test_archive_credits_tied_runners_up_and_allows_cooldown(archive):
    from rootiq.api.schemas import Archive

    # A fourth signal starts during cooldown. It must not require another alert.
    data = Telemetry(
        incident_id=ID,
        metrics={
            "a_cpu": [1] * 240 + [9] * 181,
            "b_cpu": [1] * 240 + [5] * 181,
            "c_cpu": [1] * 240 + [5] * 181,
            "d_cpu": [1] * 250 + [2] * 171,
            "e_cpu": [None] * 421,
        },
    )
    run = archive["runs"][0]
    run.update(replay(ID, data.frame()))
    alert, diagnosis = Archive.model_validate_json(json.dumps(archive)).runs[0].events
    assert len(alert.signals) == 3
    assert diagnosis.result.references == ["E001", "E002", "E003"]
    result = run["events"][1]["result"]
    result["references"].pop()
    with pytest.raises(ValueError, match="cite incorrect evidence"):
        Archive.model_validate(archive)


def test_archive_allows_no_alert_and_sparse_windows(archive):
    from rootiq.api.schemas import Archive

    run = archive["runs"][0]
    for values in ([1] * 421, [1] * 240 + [5] * 30 + [None] * 151):
        run.update(replay(ID, Telemetry(incident_id=ID, metrics={"a_cpu": values}).frame()))
        Archive.model_validate_json(json.dumps(archive))
