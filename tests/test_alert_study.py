"""Regression tests for historical alert comparisons and their evaluation boundary."""

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from rootiq.evaluation.alert_study import (
    POLICIES,
    Policy,
    compare,
    filter_checks,
    group_notifications,
)
from rootiq.replay import _detect, replay

ID = "inc_" + "a" * 32
TIMES = pd.date_range("2026-01-01", periods=501, freq="s", tz="UTC")


@pytest.fixture
def study(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import run_alert_study

    return run_alert_study


def frame(before=1, after=5):
    return pd.DataFrame({"shop_cpu": np.where(np.arange(501) < 300, before, after)}, index=TIMES)


def test_current_matches_replay_and_longer_support_does_not_move_the_estimated_onset():
    data = frame()
    runs = {p.name: run for p, run, _ in compare(ID, data)}
    assert len(runs) == len(POLICIES)
    assert runs["Current"] == replay(ID, data)
    assert runs["Current"]["events"][0]["second"] == 330
    alert, report = runs["Confirm 45s"]["events"]
    assert alert["second"] == 345 and len(alert["signals"]["shop_cpu"]["bin_medians"]) == 9
    assert alert["estimated_onset_s"] == 300 and report["second"] == 480
    assert runs["Confirm 45s"]["checks"][0]["second"] == 285


def test_drop_to_zero_is_missed_at_high_global_threshold():
    runs = {p.name: run for p, run, _ in compare(ID, frame(10, 0))}
    assert not runs["Global 24"]["events"]
    assert not runs["Global 36"]["events"]
    assert runs["Rises 24 + group"]["events"] == runs["Current"]["events"]
    assert runs["Current"]["events"][0]["signals"]["shop_cpu"]["direction"] == "down"


def test_filtering_happens_before_transition_and_cooldown():
    signal = {"direction": "up", "reference_median": 0, "threshold": 1, "bin_medians": [2] * 6}
    strong = {**signal, "bin_medians": [3] * 6}
    checks = [(270, 1, {"redis_cpu": signal}), (275, 1, {"redis_cpu": strong})]
    _, current = _detect(checks)
    _, higher = _detect(filter_checks(checks, Policy("test", 24), {}))
    assert current[0]["second"] == 270 and higher[0]["second"] == 275
    assert higher[0]["signals"]["redis_cpu"]["threshold"] == 2
    assert signal["threshold"] == 1
    with pytest.raises(ValueError):
        Policy("looser", 6)


def test_service_threshold_is_exact_and_latency_rule_retains_non_latency_decreases():
    down = {"direction": "down", "reference_median": 3, "threshold": 1, "bin_medians": [1] * 6}
    mapping = {"redis_cpu": "redis", "redis-cart_cpu": "redis-cart", "db_latency-90": "db"}
    checks = [(270, 3, dict.fromkeys(mapping, down))]
    scoped = Policy("scoped", 24, service="redis")
    latency = Policy("latency", ignore_falling_latency=True)
    assert set(next(filter_checks(checks, scoped, mapping))[2]) == {
        "redis-cart_cpu",
        "db_latency-90",
    }
    assert set(next(filter_checks(checks, latency, mapping))[2]) == {"redis_cpu", "redis-cart_cpu"}


def test_grouping_expires_from_send_and_preserves_new_signals_and_directions():
    def alert(second, **signals):
        return {"second": second, "signals": {k: {"direction": v} for k, v in signals.items()}}

    events = [
        alert(300, api_cpu="up"),
        alert(360, api_cpu="up"),
        alert(450, api_cpu="down"),
        alert(900, api_cpu="up"),
        alert(960, api_cpu="up", db_cpu="up"),
    ]
    assert [e["second"] for e in group_notifications(events, 600)] == [300, 450, 900, 960]
    assert group_notifications(events, 0) == events


def test_misses_and_incomplete_results_stay_in_denominator(study):
    label = ("RE1", int(TIMES[240].timestamp()), "shop")
    rows = []
    for data in (frame(1, 1), frame().iloc[:351], frame()):
        run = replay(ID, data)
        run["raw_alerts"] = sum(e["kind"] == "alert" for e in run["events"])
        row, signals = study.measure("test", 1, run, TIMES[0], label)
        rows.append(row)
        assert not signals
    result = study.summarize("test", rows)
    assert result["incidents"] == 3 and result["root_first"] == 1
    assert result["missed"] == result["matched_pending"] == 1
    assert result["median_alert_s"] == 90 and result["early_per_hour"] is None


def test_study_reproduces_outputs_and_never_writes_during_verification(
    study, tmp_path, monkeypatch
):
    path = tmp_path / "data/blind" / ID / "metrics.parquet"
    path.parent.mkdir(parents=True)
    data = frame()
    data.assign(time=TIMES.as_unit("s").asi8).to_parquet(path, index=False)
    records = {ID: study.digest(path)}
    labels = {ID: ("RE1", int(TIMES[340].timestamp()), "hidden_service")}
    monkeypatch.setattr(study.baseline, "inputs", lambda root: (records, labels))
    study.baseline.run(tmp_path)
    results = study.run(tmp_path)
    assert results[0]["early_alerts"] == 1
    folder = tmp_path / study.OUTPUT
    events = (folder / "events.jsonl").read_text(encoding="utf-8")
    assert "hidden_service" not in events and "inject_time" not in events
    assert json.loads(events.splitlines()[0])["second"] == 330
    study.run(tmp_path, verify_only=True)
    summary = folder / "summary.json"
    summary.write_bytes(b"changed")
    with pytest.raises(ValueError, match="summary.json"):
        study.run(tmp_path, verify_only=True)
    assert summary.read_bytes() == b"changed"
    (tmp_path / study.baseline.OUTPUT / "replay.json").write_bytes(b"changed")
    with pytest.raises(ValueError, match="saved development replay"):
        study.run(tmp_path)
    assert summary.read_bytes() == b"changed"
