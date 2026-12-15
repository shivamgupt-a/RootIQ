"""Exercise missing sources, window boundaries, score attribution and ranking credit."""

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from rootiq.evaluation.re2 import metric_services
from rootiq.ranking.fusion import (
    FusionConfig,
    log_evidence,
    metric_evidence,
    rank_evidence,
    trace_evidence,
)

CONFIG = FusionConfig()


@pytest.fixture
def runner(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import run_re2_fusion

    return run_re2_fusion


def test_constant_and_sparse_metric_references():
    first = pd.DataFrame({"a_socket": 0.0, "b_diskio": 100.0, "c_cpu": np.nan}, index=range(120))
    second = first.copy()
    second["a_socket"] = 3.0
    second["b_diskio"] = 130.0
    second["c_cpu"] = 1.0
    result = metric_evidence(first, second, metric_services(first), CONFIG).set_index("service")
    assert result.at["a", "metric_score"] == 1
    assert result.at["b", "threshold"] == 15
    assert result.at["b", "metric_score"] == 0.5
    assert pd.isna(result.at["c", "metric_score"])
    sparse = metric_evidence(first, second.iloc[1:], metric_services(first), CONFIG)
    assert sparse.metric_score.isna().all()


def messages(templates):
    return pd.DataFrame({"service": "a", "template_id": templates})


def test_template_shifts_rare_pool_and_sparse_logs():
    before = messages(["one"] * 30)
    after = messages(["two"] * 30)
    assert log_evidence(before, after, CONFIG).at["a", "logs"] == 1
    assert pd.isna(log_evidence(before, after.iloc[1:], CONFIG).at["a", "logs"])
    rare_first = messages([str(i) for i in range(30)])
    rare_second = messages([str(i) for i in range(30, 60)])
    assert log_evidence(rare_first, rare_second, CONFIG).at["a", "logs"] == 0
    twice = messages(["one"] * 60)
    assert log_evidence(before, twice, CONFIG).at["a", "logs"] == pytest.approx(0.375)


def test_trace_status_denominator_is_independent_of_latency():
    first = pd.DataFrame({"service": "a", "duration_us": 100, "status_code": [0] * 60})
    second = first.assign(status_code=[1] * 30 + [None] * 30)
    assert trace_evidence(first, second, CONFIG).at["a", "traces"] == 1
    second["status_code"] = None
    second["duration_us"] = 200
    row = trace_evidence(first, second, CONFIG).loc["a"]
    assert pd.isna(row.error_rise)
    assert row.traces == pytest.approx(0.375)
    assert pd.isna(trace_evidence(first, second.iloc[:29], CONFIG).at["a", "traces"])


def test_available_average_does_not_confuse_silence_with_an_observed_zero():
    evidence = pd.DataFrame(
        {"metrics": [0.9, 0.9, None, 0.0], "logs": [None, 0.0, None, None], "traces": np.nan},
        index=["a", "b", "c", "d"],
    )
    fused = rank_evidence(evidence, "available").set_index("service")
    assert fused.at["a", "score"] == 0.9
    assert fused.at["b", "score"] == fused.at["b", "metrics_contribution"] == 0.45
    assert pd.isna(fused.at["c", "score"]) and fused.at["d", "score"] == 0
    assert fused.loc[["c", "d"], "rank"].isna().all()
    fixed = rank_evidence(evidence, "fixed").set_index("service")
    assert fixed.at["a", "score"] == fixed.at["b", "score"] == 0.3
    assert pd.isna(fixed.at["c", "score"])
    pd.testing.assert_frame_equal(
        rank_evidence(evidence, "metrics"),
        rank_evidence(evidence.iloc[::-1].assign(logs=1.0, traces=1.0), "metrics"),
    )
    with pytest.raises(ValueError, match="unique services"):
        rank_evidence(evidence.assign(metrics=-1), "available")


def test_ties_abstentions_and_missing_roots_receive_conservative_credit(runner):
    evidence = pd.DataFrame({"metrics": [1, 1, 0]}, index=["a", "b", "c"])
    ranked = rank_evidence(evidence, "metrics").assign(incident_id="id", method="metrics")
    case = {"incident_id": "id", "scenario_group": "g", "fault": "cpu", "root_cause_service": "a"}
    results = runner.evaluate(ranked, [case]).set_index("method")
    assert results.at["metrics", "top_tie"] and not results.at["metrics", "top_1"]
    assert results.at["metrics", "top_3"] and results.at["metrics", "rr"] == 0.5
    assert results.at["traces", "abstained"] and results.at["traces", "rr"] == 0
    for service in ["c", "absent"]:
        case["root_cause_service"] = service
        assert runner.evaluate(ranked, [case]).rr.eq(0).all()


def test_exact_names_alias_sensitivity_and_observation_cutoff(runner):
    times = pd.date_range("2026-01-01", periods=361, freq="s", tz="UTC")
    metrics = pd.DataFrame({"frontend_cpu": 1.0, "absent_cpu": np.nan}, index=times)
    logs = messages(["old"] * 30 + ["new"] * 30).assign(time=times[::6][:60], service="frontend")
    spans = pd.DataFrame(
        {
            "start": times[::6][:60],
            "end": times[1::6][:60],
            "service": "frontendservice",
            "duration_us": [100] * 30 + [500] * 30,
            "status_code": None,
        }
    )
    actual = runner.predict(metrics, logs, spans, times[180], CONFIG)
    exact = actual["service_evidence"].set_index("service")
    assert set(exact.index) == {"frontend", "frontendservice"}
    assert exact.at["frontend", "metrics"] == 0 and exact.at["frontend", "logs"] == 1
    assert pd.isna(exact.at["frontend", "traces"])
    assert exact.at["frontendservice", "traces"] == pytest.approx(0.75)
    merged = actual["alias_evidence"].set_index("service")
    assert list(merged.index) == ["frontend"]
    assert merged.at["frontend", "traces"] == exact.at["frontendservice", "traces"]
    metrics.loc[times[-1]] = 1e6
    logs.loc[60] = ["future", "new", times[-1]]
    for i, pos in enumerate([179, 359, 360]):
        spans.loc[60 + i] = [times[pos], times[pos] + pd.Timedelta("2s"), "future", 2000000, 1]
    perturbed = runner.predict(metrics, logs, spans, times[180], CONFIG)
    for name, frame in actual.items():
        pd.testing.assert_frame_equal(frame, perturbed[name])


def test_held_out_assignment_rejected_before_any_telemetry_read(runner, tmp_path):
    registry = {"purpose": "re2_training_only", "cases": [{"partition": "validation"}]}
    with pytest.raises(ValueError, match="training partition"):
        runner.score_training(tmp_path, registry, CONFIG)
