"""Offline tests for three-modality registration and matched training windows."""

import json
from pathlib import Path

import pandas as pd
import pytest

from rootiq.evaluation.re2_training import training_windows

ROOT = Path(__file__).resolve().parents[1]


def test_training_periods_ignore_future_and_crossing_spans():
    times = pd.date_range("2026-01-01", periods=361, freq="s", tz="UTC")
    metrics = pd.DataFrame({"a_cpu": 1.0, "b_cpu": float("nan")}, index=times)
    metrics.loc[times[180] :, "a_cpu"] = 5.0
    metrics.loc[times[-1], "a_cpu"] = 999
    logs = pd.DataFrame(
        {
            "time": times[[0, 0, 179, 180, 360]],
            "service": ["a", "a", "a", "b", "future"],
            "template_id": ["t"] * 5,
        }
    )
    spans = pd.DataFrame(
        {
            "start": times[[179, 179, 180, 359, 360]],
            "end": [times[180], times[181], times[181], times[-1] + pd.Timedelta("1us"), times[-1]],
            "service": ["a", "cross", "b", "cross", "future"],
            "duration_us": [1000000, 2000000, 1000000, 1000001, 0],
            "status_code": pd.Series([None, 1, 1, 1, 1], dtype="Int64"),
        }
    )
    output = training_windows(metrics, logs, spans, times[180])
    windows = output["windows"]
    assert windows.metric_seconds.tolist() == [180, 180]
    assert windows.messages.tolist() == [3, 1]
    assert windows.log_seconds.tolist() == [2, 1]
    assert windows.spans.tolist() == [1, 1]
    assert windows.status_missing.tolist() == [1, 0]
    activity = output["service_activity"].set_index(["service", "period"])
    assert set(activity.index.get_level_values("service")) == {"a", "b"}
    assert activity.at[("a", "before"), "has_all_three"]
    assert pd.isna(activity.at[("a", "before"), "error_rate_known"])
    assert not activity.at[("b", "after"), "has_metrics"]
    assert pd.isna(activity.at[("a", "after"), "messages"])
    assert activity.at[("b", "after"), "error_rate_known"] == 1
    values = output["metric_activity"]
    assert values.loc[values.metric.eq("a_cpu"), "median"].tolist() == [1.0, 5.0]
    assert values.loc[values.metric.eq("b_cpu"), "median"].isna().all()
    with pytest.raises(ValueError, match="cover"):
        training_windows(metrics.iloc[1:], logs, spans, times[180])


@pytest.fixture
def small_training(tmp_path, monkeypatch):
    """Keep the real exporter, hashing and report code, substituting two tiny assignments."""
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    import prepare_re2_training_set as prep

    private = tmp_path / "data/private"
    (private / "splits").mkdir(parents=True)
    names = ["re2ob_a_cpu_1", "re2ob_b_mem_1"]
    old_id = "inc_" + "a" * 32
    cases, rows = [], []
    for number, name in enumerate(names):
        raw = private / "raw" / name
        raw.mkdir(parents=True)
        start = 1000 * (number + 1)
        onset = start + 180
        rows.append(
            {
                "case": name,
                "time_start": start,
                "time_end": start + 360,
                "inject_time": onset,
                "normal_timesteps": 180,
                "n_timesteps": 361,
                "n_metrics": 1,
                "has_logs": True,
                "has_traces": True,
                "n_logs": 1,
                "n_traces": 1,
            }
        )
        cases.append(
            {
                "partition": "train",
                "source_case": name,
                "scenario_group": f"g{number}",
                "root_cause_service": f"private_root{number}",
                "fault": "private_fault",
            }
        )
        pd.DataFrame({"time": range(start, start + 361), "a_cpu": 1.0}).to_parquet(
            raw / "metrics.parquet", index=False
        )
        pd.DataFrame(
            {"container_name": ["a"], "timestamp": [onset], "message": ["private text"]}
        ).to_parquet(raw / "logs.parquet", index=False)
        pd.DataFrame(
            [
                {
                    "traceID": "private_trace",
                    "spanID": "private_span",
                    "parentSpanID": "",
                    "serviceName": "a",
                    "startTime": onset * 1000000,
                    "startTimeMillis": onset * 1000,
                    "duration": 200,
                    "statusCode": 0,
                }
            ]
        ).to_parquet(raw / "traces.parquet", index=False)
    catalogue = pd.DataFrame(rows)
    catalogue.to_parquet(tmp_path / prep.INDEX_PATH, index=False)
    dev = {
        **cases[0],
        "incident_id": old_id,
        "counts": {"metrics": 361, "logs": 1, "traces": 1},
    }
    hashes = prep.prepare_incident(
        tmp_path, dev, catalogue.set_index("case").loc[names[0]], create=True
    )
    development = {"cases": [dev], "file_sha256": hashes}
    split = {
        "dataset_revision": "a" * 40,
        "assignments": cases,
        "provenance": {"index_sha256": prep.digest(tmp_path / prep.INDEX_PATH)},
    }
    prep.publish_json(tmp_path / prep.SPLIT_PATH, split)
    prep.publish_json(tmp_path / prep.DEVELOPMENT_PATH, development)
    monkeypatch.setattr(prep, "training_plan", lambda root: (split, names, development))
    return prep, dev


def test_offline_training_registration_audit_and_tamper_detection(small_training, tmp_path):
    import run_re2_training_audit as audit

    prep, dev = small_training
    with pytest.raises(FileNotFoundError):
        prep.prepare(tmp_path, verify_only=True)
    assert not (tmp_path / prep.IDS_PATH).exists()
    registry = prep.prepare(tmp_path)
    assert registry["cases"][0]["incident_id"] == dev["incident_id"]
    assert len(registry["file_sha256"]) == 14
    assert prep.prepare(tmp_path, verify_only=True) == registry
    summary, frames = audit.collect(tmp_path, registry)
    assert summary["windows"] == 4 and summary["windows_with_all_modalities"] == 2
    assert summary["window_totals"]["spans"] == 2
    folder = tmp_path / "reports"
    audit.report(folder, summary, frames)
    for path in folder.iterdir():
        payload = path.read_text(encoding="utf-8")
        assert "private text" not in payload and "private_trace" not in payload
        assert "re2ob_" not in payload and "inject_time" not in payload
    incident = registry["cases"][1]["incident_id"]
    blind = tmp_path / "data/blind" / incident
    assert set(pd.read_parquet(blind / "logs.parquet")) == {"time", "service", "template_id"}
    assert "source_case" not in prep.read_json(blind / "incident.json")
    (blind / "logs.parquet").write_bytes(b"altered")
    with pytest.raises(ValueError, match="registered hashes"):
        prep.prepare(tmp_path, verify_only=True)
    assert (blind / "logs.parquet").read_bytes() == b"altered"


def test_missing_file_prevents_partial_registration(small_training, tmp_path):
    prep, _ = small_training
    (tmp_path / "data/private/raw/re2ob_b_mem_1/logs.parquet").unlink()
    with pytest.raises(FileNotFoundError, match="resume"):
        prep.prepare(tmp_path)
    assert not (tmp_path / prep.REGISTRY_PATH).exists()
    assert not (tmp_path / prep.IDS_PATH).exists()


def test_ids_cannot_replace_inspected_incidents(small_training, tmp_path):
    prep, dev = small_training
    ids = {dev["source_case"]: "inc_" + "f" * 32, "re2ob_b_mem_1": dev["incident_id"]}
    (tmp_path / prep.IDS_PATH).write_text(json.dumps(ids), encoding="utf-8")
    with pytest.raises(ValueError, match="mapping"):
        prep.prepare(tmp_path)
    assert not (tmp_path / prep.REGISTRY_PATH).exists()


def test_fusion_offline_registration_and_label_boundary(small_training, tmp_path, monkeypatch):
    import run_re2_fusion as fusion

    prep, _ = small_training
    registry = prep.prepare(tmp_path)
    monkeypatch.setattr(fusion, "INPUTS", (prep.REGISTRY_PATH, prep.SPLIT_PATH))
    summary, tables = fusion.run(tmp_path)
    assert summary["incidents"] == 2 and summary["scenarios"] == 2
    assert len(tables["incident_results"]) == 18
    assert tables["comparison"].abstained.eq(2).all()
    assert tables["comparison"].mrr.eq(0).all()
    output = tmp_path / "reports"
    fusion.report(output, summary, tables)
    assert (output / "index.html").is_file()
    for name in ["rankings", "service_evidence", "alias_evidence", "metric_evidence"]:
        contents = (output / f"{name}.csv").read_text(encoding="utf-8")
        for forbidden in ["private", "re2ob_", "inject_time", "root_service", "fault"]:
            assert forbidden not in contents
    identifier = registry["cases"][0]["incident_id"]
    hashes = registry["file_sha256"].copy()
    hashes[f"data/blind/{identifier}/logs.parquet"] = "0" * 64
    with pytest.raises(ValueError, match="changed"):
        fusion.read_telemetry(tmp_path, identifier, hashes)


def test_temporal_graph_report_without_cross_service_calls(small_training, tmp_path, monkeypatch):
    import run_re2_temporal_graph as graph

    prep, _ = small_training
    prep.prepare(tmp_path)
    monkeypatch.setattr(graph, "INPUTS", (prep.REGISTRY_PATH, prep.SPLIT_PATH))
    summary, tables = graph.run(tmp_path)
    assert summary["edge_checks"] == 0 and summary["incidents_with_temporal_support"] == 0
    assert tables["comparison"].abstained.eq(2).all()
    assert tables["paired_changes"].unchanged.eq(2).all()
    output = tmp_path / "reports"
    graph.report(output, summary, tables)
    page = (output / "index.html").read_text(encoding="utf-8")
    for name in tables:
        assert f'href="{name}.csv"' in page
        content = (output / f"{name}.csv").read_text(encoding="utf-8")
        if name not in {"scenario_results", "incident_results"}:
            assert "private" not in content
        assert "private_trace" not in content and "private_span" not in content
