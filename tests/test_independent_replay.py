"""Exercise the independent replay protocol without any RCAEval downloads."""

from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

ID = "inc_" + "a" * 32


def test_miss_audit_reports_new_signals_only_once_during_cooldown(runner):
    from audit_replay_misses import blocked_signals

    data = pd.DataFrame(
        {"cache_diskio": [0] * 250 + [10] * 151, "shop_cpu": [1] * 290 + [5] * 111},
        index=pd.date_range("2020-01-01", periods=401, freq="s", tz="UTC"),
    )
    events = runner.blind_pair(ID, data)["events"]
    assert list(blocked_signals(ID, data, events, 270)) == [
        {
            "alert_offset_s": 10,
            "alert_metrics": "cache_diskio",
            "suppressed_offset_s": 50,
            "new_metrics": "shop_cpu",
        }
    ]


@pytest.fixture
def runner(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import run_independent_replay

    return run_independent_replay


def test_frozen_protocol_matches_sources(runner):
    assert runner.protocol(runner.ROOT) == runner.read_json(runner.ROOT / runner.PUBLIC)


def test_empty_recording_kept_and_unrecognized_metrics_logged(runner):
    data = pd.DataFrame(
        {"shop_cpu": [1] * 721, "unrecognized": [0] * 721},
        index=pd.date_range("2020-01-01", periods=721, freq="s", tz="UTC"),
    )
    pair = runner.blind_pair(ID, data)
    assert pair["metrics"] == 1 and pair["excluded"] == ["unrecognized"]
    assert pair["sent"] == {"Current": [], "Group 10m": []}
    with pytest.raises(ValueError, match="supported"):
        runner.blind_pair(ID, data[["unrecognized"]])
    with pytest.raises(ValueError, match="Incomplete"):
        runner.evaluate([pair, pair], {ID: None})


@pytest.mark.parametrize("mode", ["saved", "lost", "delayed", "no_change"])
def test_paired_decision_detects_suppressed_or_delayed_fault(runner, mode):
    alerts = []
    for number, second in enumerate([270, 360, 520, 600], 1):
        alerts.append(
            {
                "kind": "alert",
                "alert_id": f"A{number:03}",
                "second": second,
                "estimated_onset_s": second - 30,
                "signals": {
                    "shop_cpu": {
                        "reference_median": 1.0,
                        "threshold": 0.6,
                        "direction": "up",
                        "bin_medians": [5.0] * 6,
                    }
                },
            }
        )
    ids = [a["alert_id"] for a in alerts]
    grouped = {
        "saved": [ids[0], *ids[2:]],
        "lost": ids[:1],
        "delayed": [ids[0], ids[3]],
        "no_change": ids,
    }[mode]
    start = pd.Timestamp("2020-01-01", tz="UTC")
    run = {
        "start": start.isoformat(),
        "incident_id": ID,
        "excluded": [],
        "metrics": 1,
        "checks": [{"second": 270, "eligible": 1}],
        "events": [
            *alerts,
            {
                "kind": "diagnosis",
                "alert_id": ids[2],
                "second": 670,
                "result": {"services": [{"service": "shop", "rank": 1}], "outcome": "ranked"},
            },
        ],
        "sent": {"Current": ids, "Group 10m": grouped},
    }
    case = SimpleNamespace(
        inject_time=int(start.timestamp()) + 480,
        root_cause_service="shop",
        fault="f1",
        repetition=1,
    )
    report = runner.evaluate([run], {ID: case})
    assert report["grouping_passed"] == (mode == "saved")
    assert report["changes"]["lost"] == int(mode == "lost")
    assert report["changes"]["delayed"] == int(mode == "delayed")
    assert report["changes"]["lost_first"] == int(mode in ("lost", "delayed"))
    assert report["overall"][1]["missed"] == int(mode == "lost")


@pytest.fixture
def example(tmp_path, runner, monkeypatch):
    private = tmp_path / runner.PRIVATE
    private.mkdir(parents=True)
    (private / "plan.json").write_bytes(b"{}")
    path = tmp_path / runner.RAW / "example" / "metrics.parquet"
    path.parent.mkdir(parents=True)
    start = 1700000000
    pd.DataFrame({"time": range(start, start + 721), "shop_cpu": [1] * 360 + [5] * 361}).to_parquet(
        path, index=False
    )
    cases = pd.DataFrame(
        [
            dict(
                n_timesteps=721,
                n_metrics=1,
                time_start=start,
                time_end=start + 720,
                normal_timesteps=360,
                inject_time=start + 360,
                root_cause_service="shop",
                fault="f1",
                repetition=1,
            )
        ],
        index=["example"],
    )
    monkeypatch.setattr(runner, "plan", lambda root: (cases, {"example": ID}, set()))
    return path


def test_prior_or_changed_file_is_rejected(tmp_path, runner, example):
    cases, ids, _ = runner.plan(tmp_path)
    with pytest.raises(ValueError, match="previously used"):
        runner.prepare(tmp_path, cases, ids, {runner.digest(example)})
    with pytest.raises(ValueError, match="changed"):
        runner.score({ID: (example, "wrong")})


def test_event_batch_precedes_label_join_and_verification_is_read_only(
    tmp_path, runner, example, monkeypatch
):
    events = tmp_path / runner.PRIVATE / "events.json"
    evaluate = runner.evaluate

    def checked(runs, labels):
        assert runner.read_json(events)["runs"] == runs
        text = events.read_text(encoding="utf-8")
        assert "inject_time" not in text and "root_cause_service" not in text
        return evaluate(runs, labels)

    monkeypatch.setattr(runner, "evaluate", checked)
    report = runner.run(tmp_path)
    assert report["overall"][0]["root_first"] == 1
    assert runner.run(tmp_path, verify_only=True) == report
    html = tmp_path / runner.OUTPUT / "index.html"
    html.write_bytes(b"changed")
    with pytest.raises(ValueError, match="index.html"):
        runner.run(tmp_path, verify_only=True)
    assert html.read_bytes() == b"changed"
    events.write_bytes(b"changed")
    with pytest.raises(ValueError, match="events.json"):
        runner.run(tmp_path)
    assert events.read_bytes() == b"changed"
