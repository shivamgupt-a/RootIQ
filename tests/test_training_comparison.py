"""Guard temporal alignment, missing evidence, and strict blind prediction export."""

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from rootiq.detection import DetectorConfig, StatisticalDetector
from rootiq.evaluation.comparison_report import paired_intervals
from rootiq.evaluation.windows import incident_windows

SETTINGS = {"n_estimators": 16, "reference_quantile": 0.95, "random_state": 42}
PROTOCOL = {
    "reference_minutes": 4,
    "normal_check_minutes": 1,
    "post_minutes": 5,
    "detector": {},
}


@pytest.fixture
def comparison(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import run_training_comparison

    return run_training_comparison


def incident():
    times = pd.date_range("2025-01-01", periods=620, freq="s", tz="UTC")
    data = pd.DataFrame(
        {
            "cart_cpu": np.sin(np.arange(len(times)) / 13),
            "cart_latency": np.cos(np.arange(len(times)) / 7),
            "checkout_error": 0.0,
            "unavailable_mem": np.nan,
            "unknown_field": 123.0,
        },
        index=times,
    )
    return data, times[300]


def test_nonoverlapping_windows_with_strict_end():
    frame, onset = incident()
    windows = incident_windows(frame, onset, PROTOCOL)
    assert [len(w) for w in windows] == [240, 60, 300]
    pd.testing.assert_frame_equal(pd.concat(windows), frame.iloc[:600])
    with pytest.raises(ValueError, match="cover"):
        incident_windows(frame.iloc[1:], onset, PROTOCOL)


def test_paired_export_keeps_unavailable_candidates_and_ignores_future(comparison):
    frame, onset = incident()
    frame.loc[onset:, "checkout_error"] = 1.0
    first = comparison.predict(frame, onset, PROTOCOL, SETTINGS)
    frame.loc[onset + pd.Timedelta(minutes=5) :, :] = 1e10
    second = comparison.predict(frame, onset, PROTOCOL, SETTINGS)
    for prediction, repeated in zip(first, second, strict=True):
        exported = json.loads(json.dumps(prediction, allow_nan=False))
        assert exported["ranking"] == repeated["ranking"]
        assert exported["normal_alert_bins"] == repeated["normal_alert_bins"]
        assert exported["processing_seconds"] == pytest.approx(
            exported["method_seconds"] + exported["shared_preparation_seconds"]
        )
        assert (exported["reference_bins"], exported["normal_bins"], exported["post_bins"]) == (
            47,
            11,
            59,
        )
        candidates = {r["service"]: r for r in exported["ranking"]}
        assert set(candidates) == {"cart", "checkout", "unavailable"}
        assert candidates["unavailable"]["first_confirmation_utc"] is None
        assert candidates["unavailable"]["coverage"] == 0
        assert candidates["checkout"]["first_confirmation_utc"] == "2025-01-01T00:05:15+00:00"
        assert {"root_cause_service", "fault", "inject_time", "source_case"}.isdisjoint(exported)


def test_missing_service_vector_and_gap_break_confirmation(comparison):
    frame, onset = incident()
    frame.iloc[310:315, 0] = np.nan
    reference, _, post = comparison.match_coverage(
        incident_windows(frame, onset, PROTOCOL), DetectorConfig()
    )
    assert post.iloc[10:15]["cart_latency"].isna().all()
    base = StatisticalDetector().fit(reference)
    model = comparison.ServiceIsolationForest(base.config, **SETTINGS)
    fitted = base.completed_bins(reference, base.reference_end)
    model.fit(fitted, base.reference)
    with pytest.raises(ValueError, match="follow"):
        model.score(fitted)
    bins = base.completed_bins(post, post.index.max()).iloc[:6].copy()
    with pytest.raises(ValueError, match="grid"):
        model.score(bins.shift(freq="1s"))
    with pytest.raises(ValueError, match="counts"):
        model.fit(fitted.iloc[1:], base.reference)
    pd.testing.assert_frame_equal(
        model.score(bins).ranking, model.score(bins.tz_convert("Asia/Kolkata")).ranking
    )
    bins["checkout_error"] = 1.0
    scored = model.score(bins.drop(bins.index[2]))
    assert scored.confirmed.checkout.tolist() == [False, False, False, False, False, True]
    assert pd.isna(scored.strength.checkout.iloc[2])
    assert pd.isna(scored.strength.cart.iloc[2])
    assert model.score(bins).confirmed.checkout.iloc[2]


def test_forest_learns_only_varying_reference_features_and_scores_without_refitting(comparison):
    frame, onset = incident()
    reference, _, post = incident_windows(frame, onset, PROTOCOL)
    base = StatisticalDetector().fit(reference)
    model = comparison.ServiceIsolationForest(base.config, **SETTINGS)
    training_bins = base.completed_bins(reference, base.reference_end)
    model.fit(training_bins, base.reference)
    assert set(model.models) == {"cart"}
    names, estimator, cutoff = model.models["cart"]
    assert set(names) == {"cart_cpu", "cart_latency"}
    assert estimator.n_features_in_ == 2
    bins = base.completed_bins(post, post.index.max())
    # Trees can send an out-of-range point to a common leaf. Exercise the
    # actual learned boundary using the highest- and lowest-scoring vectors.
    profile = base.reference.loc[names]
    x = (training_bins[names] - profile.center) / profile.scale
    anomaly = -estimator.score_samples(x.to_numpy())
    assert anomaly.min() < cutoff < anomaly.max()
    bins.loc[:, names] = training_bins[names].iloc[anomaly.argmax()].to_numpy()
    before = model.score(bins)
    assert before.confirmed.cart.iloc[2:].all()
    bins.loc[bins.index[8:], names] = training_bins[names].iloc[anomaly.argmin()].to_numpy()
    after = model.score(bins[bins.columns[::-1]])
    assert not after.confirmed.cart.iloc[8:].any()
    pd.testing.assert_frame_equal(before.strength.iloc[:8], after.strength.iloc[:8])
    assert model.models["cart"][1] is estimator and model.models["cart"][2] == cutoff


def test_resampling_keeps_scenarios_paired():
    rows = pd.DataFrame(
        [
            {"method": method, "scenario_group": group, "incidents": 5, "top1": rate, "mrr": rate}
            for group, rate in [("a", 0.2), ("b", 0.8)]
            for method in ["isolation_forest", "statistical"]
        ]
    )
    assert paired_intervals(rows)["top1"]["percentile_95"] == [0.0, 0.0]
    with pytest.raises(ValueError, match="both methods"):
        paired_intervals(rows.iloc[1:])


def test_no_credit_for_zero_evidence_or_absent_root(comparison):
    case = {"root_cause_service": "cart", "fault": "cpu", "scenario_group": "group"}
    prediction = {
        "ranking": [{"service": "cart", "score": 0, "coverage": 0.0}],
        "normal_alert_bins": 0,
    }
    result = comparison.evaluate(prediction, case)
    assert result["abstained"] and result["top_candidate"] is None
    assert result["rr"] == 0 and result["root_rank"] is None
    prediction["ranking"] = [{"service": "other", "score": 1.0, "coverage": 1.0}]
    assert not comparison.evaluate(prediction, case)["hit_at_3"]


@pytest.mark.parametrize("bad_names", [["held_out"], ["one"], ["one", "one"]])
def test_training_preparation_rejects_wrong_members_before_file_access(
    comparison, bad_names, tmp_path
):
    split = {
        "assignments": [
            {"source_case": "one", "partition": "train"},
            {"source_case": "two", "partition": "train"},
            {"source_case": "held_out", "partition": "validation"},
        ]
    }
    with pytest.raises(ValueError, match="validation, test|complete assigned|unique"):
        comparison.prepare(tmp_path, split, bad_names, verify_only=True)
