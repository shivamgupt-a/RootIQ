"""Temporal ranking invariants on label-free synthetic telemetry."""

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from rootiq.ranking.temporal import (
    TemporalConfig,
    call_samples,
    edge_evidence,
    metric_confirmations,
    rank_temporal,
)

CONFIG = TemporalConfig()


def test_calls_use_same_trace_and_wait_for_completion_without_double_counting():
    spans = pd.DataFrame(
        [
            ("a", "1", None, "caller", 10000, 10),
            ("a", "2", "1", "db", 2000, 7),
            ("a", "3", "1", "db", 1000, 15),
            ("a", "4", "1", "caller", 2000, 7),
            ("a", "5", "1", "cache", 1000, 13),
            ("b", "2", "1", "orphan", 1000, 8),
            ("c", "1", None, "other", 5000, 5),
            ("c", "2", "1", "db", 1000, 4),
        ],
        columns=["trace_id", "span_id", "parent_span_id", "service", "duration_us", "end"],
    ).assign(status_code=0)
    calls = call_samples(spans.sample(frac=1, random_state=4))
    assert list(calls.columns) == ["caller", "callee", "observed_at", "duration_ms"]
    assert calls.to_records(index=False).tolist() == [
        ("other", "db", 5, 5.0),
        ("caller", "db", 10, 10.0),
        ("caller", "cache", 13, 10.0),
    ]


def test_sparse_and_absent_bins_break_metric_persistence():
    times = pd.timedelta_range("0s", periods=60, freq="s")
    frame = pd.DataFrame({"db_cpu": 100.0}, index=times).drop(times[10:20])
    frame.loc[times[30:33], "db_cpu"] = np.nan
    details = pd.DataFrame(
        [{"metric": "db_cpu", "before_median": 10, "after_median": 100, "threshold": 5}]
    )
    evidence = pd.DataFrame({"strongest_metric": ["db_cpu", None]}, index=["db", "a"])
    seconds = metric_confirmations(frame, details, evidence, CONFIG)
    assert seconds["db"] == 60 and pd.isna(seconds["a"])
    frame.loc[times[50:], "db_cpu"] = 0
    assert metric_confirmations(frame, details, evidence, CONFIG).isna().all()


def samples(start=0, *, caller="api", duration=10):
    return pd.DataFrame(
        {
            "caller": caller,
            "callee": "db",
            "observed_at": pd.to_timedelta([start + i for i in range(30)], unit="s"),
            "duration_ms": duration,
        }
    )


def services(second=20):
    return pd.DataFrame(
        {
            "metrics": [0.8, 0, np.nan],
            "logs": [0.2, 1, 1],
            "metric_confirmed_s": pd.array([second, None, None], dtype="Int64"),
            "strongest_metric": ["db_cpu", None, None],
        },
        index=["db", "api", "web"],
    )


@pytest.mark.parametrize(
    ("change", "start", "status"),
    [
        (20, 0, "same_bin"),
        (30, 0, "caller_first"),
        (20, 10, "supports_callee"),
        (20, 60, "supports_callee"),
        (20, 70, "lag_exceeds_limit"),
        (None, 0, "no_callee_confirmation"),
    ],
)
def test_lag_gate_and_graph_control(change, start, status):
    edges = edge_evidence(
        samples(), samples(start, duration=50), services(change), CONFIG, seconds=180
    )
    edge = edges.iloc[0]
    assert edge.status == status
    assert edge.caller_confirmed_s == start + 20
    assert edge.graph_support == pytest.approx(0.1875 if change else 0)
    assert edge.temporal_support == (edge.graph_support if status == "supports_callee" else 0)


def test_graph_uses_one_strongest_caller_and_never_promotes_missing_metrics():
    evidence = services()
    before = pd.concat([samples(caller=name) for name in ("api", "web")])
    after = pd.concat([samples(10, duration=25), samples(10, caller="web", duration=50)])
    edges = edge_evidence(before, after, evidence, CONFIG, seconds=180)
    result = rank_temporal(evidence, edges, CONFIG).set_index(["method", "service"])
    enhanced = result.loc[("temporal_graph", "db")]
    assert enhanced.score == pytest.approx(0.8 + 0.05 + 0.1875)
    assert enhanced.supporting_caller == "web"
    assert result.at[("temporal_no_logs", "db"), "score"] == pytest.approx(0.9875)
    assert result.at[("local", "db"), "score"] == pytest.approx(0.85)
    assert result.at[("temporal_graph", "api"), "score"] == 0
    assert pd.isna(result.at[("temporal_graph", "web"), "score"])
    assert result["rank"].count() == 5


def test_sparse_or_missing_calls_fail_closed():
    evidence = services()
    empty = samples().iloc[:0]
    for current in (empty, samples(10, duration=50).iloc[:29]):
        edge = edge_evidence(samples(), current, evidence, CONFIG, seconds=180).iloc[0]
        assert edge.status == "insufficient_calls" and edge.graph_support == 0
    with pytest.raises(ValueError, match="period"):
        edge_evidence(samples(), samples(160), evidence, CONFIG, seconds=180)
    empty_edges = edge_evidence(empty, empty, evidence, CONFIG, seconds=180)
    results = rank_temporal(evidence, empty_edges, CONFIG)
    assert results.graph_contribution.eq(0).all()


def test_window_cutoff_applies_to_both_ends_of_trace_join(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    from run_re2_temporal_graph import predict

    times = pd.date_range("2026-01-01", periods=361, freq="s", tz="UTC")
    metrics = pd.DataFrame({"db_cpu": [1] * 180 + [10] * 181}, index=times)
    logs = pd.DataFrame({"time": times[:0], "service": "db", "template_id": "t"})
    rows = []
    for i in [*range(30), *range(190, 220)]:
        duration = 10000 if i < 180 else 50000
        for service, name, parent, us in [("api", "p", None, duration), ("db", "c", "p", 2000)]:
            end = times[i] + pd.Timedelta(microseconds=us)
            rows.append((str(i), name, parent, service, times[i], end, us, None))
    spans = pd.DataFrame(
        rows,
        columns=[
            "trace_id",
            "span_id",
            "parent_span_id",
            "service",
            "start",
            "end",
            "duration_us",
            "status_code",
        ],
    )
    original = predict(metrics, logs, spans, times[180], CONFIG)
    edge = original["edge_evidence"].iloc[0]
    assert (edge.callee_confirmed_s, edge.caller_confirmed_s, edge.lag_s) == (20, 30, 10)
    assert edge.temporal_support > 0
    # A crossing parent, an unresolved child and a future call cannot create another edge.
    for i in (179, 359, 360):
        spans.loc[len(spans)] = [
            str(i),
            "p",
            None,
            "ignored",
            times[i],
            times[i] + pd.Timedelta("2s"),
            2000000,
            0,
        ]
        spans.loc[len(spans)] = [str(i), "c", "p", "db", times[i], times[i], 0, 0]
    changed = predict(metrics, logs, spans, times[180], CONFIG)
    pd.testing.assert_frame_equal(original["edge_evidence"], changed["edge_evidence"])
    assert "ignored" not in changed["rankings"].service.values
