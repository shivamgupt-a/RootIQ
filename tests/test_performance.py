"""Verify benchmark accounting and output without private recordings or speed thresholds."""

import csv
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rootiq.api import MAX_BODY, analysis_app


@pytest.fixture
def runner(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import run_performance

    return run_performance


def test_latency_and_resource_units(runner):
    durations = [ms * 1_000_000 for ms in range(20, 0, -1)]
    result = runner.summarize(durations, wall_s=0.25, cpu_s=0.2, peak=128 * 2**20)
    assert result["p50_ms"] == 10.5
    assert result["p95_ms"] == 19
    assert result["requests_per_s"] == 80
    assert result["cpu_one_core_pct"] == 80
    assert result["peak_mib"] == 128
    with pytest.raises(ValueError):
        runner.summarize([], wall_s=1, cpu_s=1, peak=1)


def test_maximum_telemetry_preserves_blind_replay_and_one_shift(runner):
    case = runner.synthetic(80, 4201)
    body = runner.encode(case, "replay")
    assert len(body) < MAX_BODY
    assert "onset_s" not in json.loads(body)
    assert json.loads(runner.encode(case, "diagnose"))["onset_s"] == 240
    with TestClient(analysis_app()) as client:
        response = client.post(
            "/v1/replay", content=body, headers={"Content-Type": "application/json"}
        )
        assert response.status_code == 200
        assert runner.validate(case, "replay", response.content) == 1
        data = response.json()
        data["events"][1]["second"] -= 1
        with pytest.raises(ValueError, match="event times"):
            runner.validate(case, "replay", json.dumps(data))


def test_live_worker_rotates_inputs_excludes_warmup_and_reports(runner, tmp_path):
    from performance_report import breakdown, write

    cases = [runner.synthetic(8, n) for n in (421, 481)]
    row = runner.measure("test", cases, "diagnose", 3)
    assert row["warmup"] == 5
    assert row["requests"] == len(row["latency_ns"]) == 4
    assert row["peak_mib"] >= row["peak_after_warmup_mib"] > 0
    assert row["wall_s"] >= sum(row["latency_ns"]) / 1e9
    report = {"environment": runner.environment(), "results": [row]}
    assert runner.SYNTHETIC_ID not in json.dumps(report)
    row["latency_ns"] = [1_000_000, 2_000_000, 5_000_000, 10_000_000]
    assert [entry[-1] for entry in breakdown(row)] == ["3.00", "6.00"]
    write(report, tmp_path)
    with (tmp_path / "samples.csv").open(encoding="utf-8") as stream:
        assert [r["recording"] for r in csv.DictReader(stream)] == ["1", "2", "1", "2"]
    assert "POST /v1/diagnose" in (tmp_path / "index.html").read_text(encoding="utf-8")


def test_fail_closed_on_error_or_incomplete_result(runner):
    class FailedClient:
        status = 503

        def request(self, *args):
            pass

        def getresponse(self):
            return self

        def read(self):
            return b""

    with pytest.raises(RuntimeError, match="503"):
        runner.post(FailedClient(), "diagnose", b"{}")
    with pytest.raises(ValueError, match="incomplete evidence"):
        runner.validate(
            runner.synthetic(8, 721),
            "diagnose",
            json.dumps({"incident_id": runner.SYNTHETIC_ID, "evidence": []}),
        )
