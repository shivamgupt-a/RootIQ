"""Contract and temporal tests for the first reusable diagnostic baseline."""

import json

import numpy as np
import pandas as pd
import pytest

from rootiq.data.schema import metric_identity
from rootiq.detection import DetectorConfig, StatisticalDetector
from rootiq.ranking import rank_services


def reference_frame() -> pd.DataFrame:
    index = pd.date_range("2020-01-01", periods=300, freq="s", tz="UTC")
    return pd.DataFrame(
        {
            "service_cpu": np.repeat(np.tile([9.0, 10.0, 11.0, 10.0], 15), 5),
            "other_error": np.zeros(300),
        },
        index=index,
    )


def monitor_frame(seconds: int = 120) -> pd.DataFrame:
    index = pd.date_range("2020-01-01T00:05:00Z", periods=seconds, freq="s")
    return pd.DataFrame(
        {"service_cpu": np.full(seconds, 10.0), "other_error": np.zeros(seconds)}, index=index
    )


def test_short_excursion_does_not_pass_persistence() -> None:
    model = StatisticalDetector().fit(reference_frame())
    monitor = monitor_frame()
    monitor.iloc[30:40, 0] = 30
    assert not model.score(monitor).confirmed.to_numpy().any()
    monitor.iloc[40:55, 0] = 30
    result = model.score(monitor)
    evidence = result.metric_evidence.loc["service_cpu"]
    assert evidence.first_confirmation_utc == "2020-01-01T00:05:45+00:00"
    assert evidence.support_start_utc == "2020-01-01T00:05:30+00:00"


def test_incomplete_bins_and_future_values_cannot_change_prefix() -> None:
    model = StatisticalDetector().fit(reference_frame())
    monitor = monitor_frame()
    cutoff = monitor.index[37]
    before = model.score(monitor, cutoff=cutoff)
    monitor.loc[monitor.index > cutoff, "service_cpu"] = 1e20
    after = model.score(monitor, cutoff=cutoff)
    pd.testing.assert_frame_equal(before.scores, after.scores)
    pd.testing.assert_frame_equal(before.metric_evidence, after.metric_evidence)
    assert before.scores.index.max() <= cutoff
    assert before.scores.index.max() == pd.Timestamp("2020-01-01T00:05:35Z")


def test_missing_bin_breaks_a_persistent_run() -> None:
    model = StatisticalDetector().fit(reference_frame())
    monitor = monitor_frame()
    monitor.iloc[:40, 0] = 30
    monitor.iloc[10:15, 0] = np.nan
    result = model.score(monitor)
    assert result.metric_evidence.loc["service_cpu", "first_confirmation_utc"] == (
        "2020-01-01T00:05:30+00:00"
    )
    assert pd.isna(result.scores.loc["2020-01-01T00:05:15Z", "service_cpu"])


@pytest.mark.parametrize("dtype", ["Int64", "Float64"])
def test_nullable_constant_reference_and_missing_samples(dtype):
    model = StatisticalDetector().fit(reference_frame().astype(dtype))
    monitor = monitor_frame().astype(dtype)
    monitor["other_error"] = pd.Series(1, index=monitor.index, dtype=dtype)
    monitor.iloc[10:15, 1] = pd.NA
    result = model.score(monitor)
    assert pd.isna(result.scores.other_error.iloc[2])
    assert result.confirmed.other_error.iloc[:6].tolist() == [False] * 5 + [True]


def test_failed_refit_keeps_previous_model_and_rejects_invalid_state():
    model = StatisticalDetector().fit(reference_frame())
    state = model.to_state()
    with pytest.raises(ValueError, match="Not enough"):
        model.fit(monitor_frame(10))
    with pytest.raises(ValueError, match="supported"):
        model.fit(reference_frame().rename(columns=lambda x: x + "_unknown"))
    assert model.to_state() == state
    with pytest.raises(ValueError, match="cadence"):
        StatisticalDetector.from_state({**state, "cadence_seconds": np.nan})
    variable = next(r for r in state["reference_metrics"] if r["metric"] == "service_cpu")
    variable["scale"] = 0.0
    with pytest.raises(ValueError, match="scale"):
        StatisticalDetector.from_state(state)


def test_constant_reference_change_is_bounded_and_identified() -> None:
    model = StatisticalDetector().fit(reference_frame())
    monitor = monitor_frame()
    monitor["other_error"] = 1.0
    result = model.score(monitor)
    evidence = result.metric_evidence.loc["other_error"]
    assert evidence.evidence_type == "constant_reference_change"
    assert evidence.confirmed_strength_p90 == model.config.threshold
    assert 0 < evidence.metric_score <= model.config.threshold
    assert pd.isna(evidence.reference_scale)


def test_missing_feature_stays_unavailable_and_new_features_are_reported() -> None:
    model = StatisticalDetector().fit(reference_frame())
    monitor = monitor_frame().drop(columns="service_cpu")
    monitor["previously_unseen_cpu"] = 1e9
    result = model.score(monitor)
    assert result.metric_evidence.loc["service_cpu", "status"] == "unavailable"
    assert result.metric_evidence.loc["service_cpu", "coverage"] == 0
    assert result.unknown_metrics == ["previously_unseen_cpu"]
    assert not result.confirmed.to_numpy().any()


def test_feature_order_and_json_state_round_trip_preserve_predictions() -> None:
    model = StatisticalDetector().fit(reference_frame())
    monitor = monitor_frame()
    monitor["service_cpu"] = 50
    saved = json.loads(json.dumps(model.to_state(), allow_nan=False))
    restored = StatisticalDetector.from_state(saved)
    pd.testing.assert_frame_equal(
        model.score(monitor).metric_evidence,
        restored.score(monitor[monitor.columns[::-1]]).metric_evidence,
    )


def test_monitoring_cannot_overlap_fitted_reference() -> None:
    model = StatisticalDetector().fit(reference_frame())
    with pytest.raises(ValueError, match="follow"):
        model.score(reference_frame())


def test_missing_reference_is_not_fitted_as_a_healthy_constant() -> None:
    reference = reference_frame()
    reference["other_error"] = np.nan
    model = StatisticalDetector().fit(reference)
    result = model.score(monitor_frame())
    assert result.metric_evidence.loc["other_error", "status"] == "insufficient_reference"
    assert result.metric_evidence.loc["other_error", "coverage"] == 0


def test_large_deviations_are_capped_without_changing_reference() -> None:
    model = StatisticalDetector().fit(reference_frame())
    original = model.reference.copy(deep=True)
    monitor = monitor_frame()
    monitor["service_cpu"] = 1e20
    result = model.score(monitor)
    assert result.scores["service_cpu"].max() == model.config.severity_cap
    pd.testing.assert_frame_equal(model.reference, original)


def test_service_ranking_uses_all_components_and_abstains_without_evidence() -> None:
    model = StatisticalDetector().fit(reference_frame())
    monitor = monitor_frame()
    normal = rank_services(model.score(monitor))
    assert set(normal.service) == {"other", "service"}
    assert normal.score.eq(0).all()
    monitor["service_cpu"] = 30
    severity = rank_services(model.score(monitor))
    earliest = rank_services(model.score(monitor), method="earliest")
    assert severity.iloc[0].service == earliest.iloc[0].service == "service"
    assert severity.iloc[0].supporting_metrics == ["service_cpu"]
    assert severity.iloc[0].score_type == "heuristic_suspicion"


@pytest.mark.parametrize(
    "name,expected",
    [
        ("checkoutservice_latency-90", ("checkoutservice", "latency")),
        ("checkoutservice_latency-50", ("checkoutservice", "latency")),
        ("frontend-external_workload", ("frontend-external", "load")),
        ("service_with_underscores_cpu", ("service_with_underscores", "cpu")),
        ("service_latency-101", ("service_latency-101", "unknown")),
        ("_cpu", ("_cpu", "unknown")),
        ("service_latency-²", ("service_latency-²", "unknown")),
    ],
)
def test_verified_schema_variants_do_not_create_fake_services(name, expected) -> None:
    assert metric_identity(name) == expected


def test_unknown_reference_fields_are_flagged_and_excluded_from_candidates() -> None:
    reference = reference_frame()
    reference["service_latency-90"] = reference.service_cpu / 100
    reference["unsupported_column"] = reference.service_cpu
    model = StatisticalDetector().fit(reference)
    monitor = monitor_frame()
    monitor["service_latency-90"] = 30.0
    monitor["unsupported_column"] = 1e20
    result = model.score(monitor)
    ranking = rank_services(result)
    assert set(ranking.service) == {"service", "other"}
    assert ranking.iloc[0].service == "service"
    assert result.metric_evidence.loc["unsupported_column", "status"] == "unsupported_metric"
    assert result.metric_evidence.loc["unsupported_column", "metric_score"] == 0


def test_different_timezone_inputs_have_identical_utc_outputs() -> None:
    reference, monitor = reference_frame(), monitor_frame()
    monitor.service_cpu = 30.0
    utc_result = StatisticalDetector().fit(reference).score(monitor)
    local_result = (
        StatisticalDetector()
        .fit(reference.tz_convert("Asia/Kolkata"))
        .score(monitor.tz_convert("Asia/Kolkata"))
    )
    pd.testing.assert_frame_equal(utc_result.metric_evidence, local_result.metric_evidence)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"persistence_bins": 0},
        {"threshold": float("nan")},
        {"min_bin_coverage": 1.5},
        {"severity_cap": 1.0},
    ],
)
def test_invalid_config_is_rejected(kwargs: dict) -> None:
    with pytest.raises(ValueError):
        DetectorConfig(**kwargs)
