"""Test statistical safeguards that materially change EDA interpretation."""

import numpy as np
import pandas as pd
import pytest

from rootiq.eda.analysis import (
    analyse_incident,
    bootstrap_median_change,
    reference_scale,
    split_windows,
    window_statistics,
)
from rootiq.eda.report import narrative


def test_windows_have_no_boundary_overlap() -> None:
    index = pd.date_range("2020-01-01", periods=241, freq="s", tz="UTC")
    frame = pd.DataFrame({"service_cpu": np.arange(len(index))}, index=index)
    onset = index[120]
    before, after = split_windows(frame, onset, 1)
    assert len(before) == len(after) == 60
    assert onset not in before.index and onset in after.index
    assert before.index.intersection(after.index).empty


def test_constant_reference_is_not_divided_by_arbitrary_epsilon() -> None:
    before = pd.DataFrame({"service_error": np.zeros(100)})
    after = pd.DataFrame({"service_error": np.ones(100)})
    row = window_statistics(before, after).loc["service_error"]
    assert row.scale_policy == "constant_reference"
    assert pd.isna(row.standardized_median_change)
    assert pd.isna(row.relative_median_change_percent)
    assert row.median_change == 1


def test_post_values_cannot_change_reference_scale() -> None:
    before = pd.DataFrame({"service_cpu": np.arange(100, dtype=float)})
    first = window_statistics(before, before + 10)
    second = window_statistics(before, before * 1_000_000)
    assert (
        first.loc["service_cpu", "reference_scale"] == second.loc["service_cpu", "reference_scale"]
    )


def test_roundoff_only_variation_is_not_a_useful_scale() -> None:
    scale, policy = reference_scale(pd.Series([0.0046, 0.0046 + 1e-18] * 50))
    assert np.isnan(scale)
    assert policy == "constant_reference"


def test_block_bootstrap_is_reproducible_and_preserves_constant_offset() -> None:
    before, after = pd.Series(np.zeros(120)), pd.Series(np.full(120, 5.0))

    def run():
        return bootstrap_median_change(
            before, after, repetitions=100, block_rows=20, rng=np.random.default_rng(7)
        )

    assert run() == run() == (5.0, 5.0)


def test_incomplete_comparison_window_is_rejected() -> None:
    index = pd.date_range("2020-01-01", periods=121, freq="s", tz="UTC")
    frame = pd.DataFrame({"service_cpu": np.arange(len(index))}, index=index)
    with pytest.raises(ValueError, match="complete windows"):
        split_windows(frame, index[60], 2)


def test_short_recording_with_nullable_or_constant_features():
    times = pd.date_range("2025-01-01", periods=721, freq="s", tz="UTC")
    frame = pd.DataFrame({"cart_cpu": 0, "cart_latency": 0}, index=times, dtype="Int64")
    frame.loc[times[:360], "cart_latency"] = pd.NA
    result = analyse_incident(frame, times[360], window_minutes=5, bootstrap_reps=50)
    assert result.sensitivity.window_minutes.unique().tolist() == [5]
    latency = result.statistics.loc["cart_latency"]
    assert pd.isna(latency.post_outside_reference_p01_p99_fraction)
    assert pd.isna(latency.bootstrap_delta_ci_low)
    assert any("No metric" in line for line in narrative(result))
