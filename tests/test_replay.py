"""Causal clock, sparse data, alert handling and development-only evaluation."""

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from rootiq.preprocessing.statistics import reference_scale
from rootiq.replay import DETECTOR, FLOOR, _thresholds, replay

ID = "inc_" + "a" * 32
TIMES = pd.date_range("2026-01-01 10:00:03", periods=701, freq="s", tz="UTC")


def recording():
    return pd.DataFrame({"api_cpu": np.where(np.arange(len(TIMES)) < 240, 1.0, 5.0)}, index=TIMES)


@pytest.fixture
def runner(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import run_replay

    return run_replay


def test_replay_separates_alert_time_estimated_onset_and_later_diagnosis():
    full = replay(ID, recording())
    alert, diagnosis = full["events"]
    assert alert["second"] == 270 and alert["estimated_onset_s"] == 240
    assert "result" not in alert and alert["kind"] == "alert"
    assert alert["signals"]["api_cpu"]["bin_medians"] == [5.0] * 6
    assert diagnosis["second"] == alert["diagnosis_due_s"] == 420
    assert diagnosis["kind"] == "diagnosis" and diagnosis["alert_id"] == alert["alert_id"]
    assert diagnosis["result"]["leaders"] == ["api"]
    assert "estimated onset" in diagnosis["result"]["limitations"]
    assert full["checks"][0] == {"second": 270, "confirmed": 1, "eligible": 1}
    json.dumps(full, allow_nan=False)


@pytest.mark.parametrize("cut", [0, 269, 270, 419, 420, 585, 590])
def test_every_prefix_equals_visible_events_even_at_batch_boundaries(cut):
    data = recording()
    full = replay(ID, data)
    data.iloc[cut + 1 :] = np.inf
    now = replay(ID, data, cutoff=TIMES[cut].tz_convert("Asia/Kolkata"))
    assert now["duration_s"] == cut
    for key in ("events", "checks"):
        assert now[key] == [entry for entry in full[key] if entry["second"] <= cut]


def test_gaps_break_a_run_and_boundary_ticks_do_not_affect_earlier_bins():
    data = recording().iloc[:271].copy()
    data.iloc[270] = 9999.0
    assert replay(ID, data)["events"][0]["signals"]["api_cpu"]["bin_medians"][-1] == 5.0
    data.iloc[245] = np.nan
    assert len(replay(ID, data)["events"]) == 1
    data.iloc[246] = np.nan
    interrupted = replay(ID, data)
    assert not interrupted["events"] and interrupted["checks"][0]["eligible"] == 0
    assert not replay(ID, data.drop(TIMES[245:250]))["events"]


def test_cutoff_can_close_bin_during_gap_but_diagnosis_waits_for_coverage():
    data = recording().drop([TIMES[270], TIMES[420], TIMES[421]])
    events = replay(ID, data)["events"]
    assert [e["second"] for e in events] == [270, 422]
    for t in [270, 419, 420, 421]:
        assert replay(ID, data, cutoff=TIMES[t])["events"] == events[:1]


def test_direction_changes_missing_reference_and_quiet_signals_do_not_trigger():
    data = recording().iloc[:271].copy()
    data.iloc[250:255] = 0.0
    data["cache_socket"] = np.nan
    data["worker_diskio"] = 8.0
    assert not replay(ID, data)["events"]
    data.iloc[240:270] = 0.0
    signals = replay(ID, data)["events"][0]["signals"]
    assert set(signals) == {"api_cpu", "worker_diskio"}
    assert all(info["direction"] == "down" for info in signals.values())


def test_only_new_signals_outside_cooldown_emit_another_alert():
    data = recording().iloc[:381].copy()
    data["api_mem"] = np.where(np.arange(len(data)) < 255, 0.0, 1.0)
    data["db_socket"] = np.where(np.arange(len(data)) < 300, 0.0, 1.0)
    events = replay(ID, data)["events"]
    assert [(a["second"], list(a["signals"])) for a in events] == [
        (270, ["api_cpu"]),
        (330, ["db_socket"]),
    ]


def test_vectorized_thresholds_agree_with_scalar_estimator():
    rows = np.array(
        [np.arange(48.0), [0.0] * 30 + [1.0] * 18, [1.0] * 47 + [9.0], [2.0] * 48, [0.0] * 48]
    )
    rows[0, :3] = np.nan
    centers, thresholds = _thresholds(rows)
    for row, center, threshold in zip(rows, centers, thresholds, strict=True):
        value, policy = reference_scale(pd.Series(row))
        noise = 0 if policy == "constant_reference" else value
        assert center == np.nanmedian(row)
        tolerance = 32 * np.finfo(float).eps * max(1.0, abs(center))
        assert threshold == pytest.approx(
            DETECTOR.threshold * max(noise, FLOOR * abs(center), tolerance), abs=1e-16
        )


def test_replay_rejects_invalid_inputs_before_scoring():
    frame = recording()
    with pytest.raises(ValueError, match="opaque"):
        replay("private_name", frame)
    with pytest.raises(ValueError, match="timezone"):
        replay(ID, frame, cutoff="2026-01-01")
    with pytest.raises(ValueError, match="No observations"):
        replay(ID, frame, cutoff=TIMES[0] - pd.Timedelta(seconds=1))
    with pytest.raises(ValueError, match="unique"):
        replay(ID, pd.concat([frame, frame]))
    with pytest.raises(ValueError, match="one-second"):
        replay(ID, frame.set_axis(pd.date_range(TIMES[0], freq="500ms", periods=len(frame))))
    with pytest.raises(ValueError, match="Unrecognized"):
        replay(ID, frame.assign(unknown_signal=1))


def test_early_exposure_counts_eligible_bins_once_and_includes_injection_boundary(runner):
    labels = {ID: ("RE1", int(TIMES[300].timestamp()), "api")}
    checks = [
        {"second": 270, "eligible": 0},
        {"second": 275, "eligible": 3},
        {"second": 300, "eligible": 1},
        {"second": 305, "eligible": 2},
    ]
    run = {"incident_id": ID, "checks": checks}
    assert runner.early_exposure([run], {ID: TIMES[0]}, labels) == 10
    assert runner.early_exposure([run], {ID: TIMES[300]}, labels) == 0


def test_evaluation_excludes_early_and_straddling_alerts_and_never_cherry_picks(runner):
    events = []
    for i, t in enumerate([270, 300, 310, 335, 405]):
        events.append({"kind": "alert", "second": t, "estimated_onset_s": t - 30, "alert_id": i})
        events.append(
            {
                "kind": "diagnosis",
                "second": t + 150,
                "alert_id": i,
                "result": {"services": [{"service": "api", "rank": 2 if i == 3 else 1}]},
            }
        )
    start = TIMES[0]
    data = {"incident_id": ID, "events": events}
    row = runner.evaluate(data, start, ("RE2", int(start.timestamp()) + 300, "api"))
    assert row["early_alerts"] == 2 and row["straddling_alerts"] == 1
    assert row["alert_delay_s"] == 35 and row["diagnosis_delay_s"] == 185
    assert row["root_rank"] == 2
    missed = runner.evaluate(data, start, ("RE2", int(start.timestamp()) + 100, "api"))
    assert missed["matched_alert"] == 0
    missed = runner.evaluate(data, start, ("RE2", int(start.timestamp()) + 80, "api"))
    assert missed["matched_alert"] is None and missed["root_rank"] is None


def test_reports_are_blind_script_safe_and_read_only_verification_detects_drift(
    runner, tmp_path, monkeypatch
):
    path = tmp_path / "data/blind" / ID / "metrics.parquet"
    path.parent.mkdir(parents=True)
    frame = recording().rename(columns={"api_cpu": "</script>_cpu"})
    frame.assign(time=TIMES.as_unit("s").asi8).to_parquet(path, index=False)
    labels = {ID: ("RE2", int(TIMES[240].timestamp()), "hidden_source")}
    records = {ID: runner.digest(path)}
    monkeypatch.setattr(runner, "inputs", lambda root: (records, labels))
    runner.run(tmp_path)
    output = tmp_path / runner.OUTPUT
    html = (output / "index.html").read_text(encoding="utf-8")
    assert "hidden_source" not in html and "</script>_cpu" not in html
    path_json = output / "replay.json"
    assert "hidden_source" not in path_json.read_text(encoding="utf-8")
    assert "inject_time" not in html and "root_rank" not in html
    runner.run(tmp_path, verify_only=True)
    path_json.write_bytes(b"changed")
    with pytest.raises(ValueError, match="replay.json"):
        runner.run(tmp_path, verify_only=True)
    assert path_json.read_bytes() == b"changed"
    path.write_bytes(path.read_bytes() + b"changed")
    monkeypatch.setattr(runner, "load_metrics", lambda _: frame)
    with pytest.raises(ValueError, match="metrics changed"):
        runner.run(tmp_path)
