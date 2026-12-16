"""Compact, time-aware descriptive analysis of one recorded incident.

Injection time is an oracle boundary for retrospective EDA, not a model feature.
All scales, quantile bounds, and thresholds are calculated from the reference
window only. No significance tests treat timestamps as independent incidents.
"""

from dataclasses import dataclass

import numpy as np
import pandas as pd

from rootiq.data.schema import metric_identity
from rootiq.data.validation import validate_observations
from rootiq.preprocessing.statistics import reference_scale


@dataclass
class IncidentEDA:
    frame: pd.DataFrame
    onset: pd.Timestamp
    reference: pd.DataFrame
    comparison: pd.DataFrame
    statistics: pd.DataFrame
    sensitivity: pd.DataFrame
    correlations: dict[str, pd.DataFrame]
    strong_pairs: pd.DataFrame
    window_minutes: int
    bootstrap_reps: int
    block_rows: int
    seed: int


def split_windows(
    frame: pd.DataFrame, onset: pd.Timestamp, minutes: int
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Use adjacent equal-duration half-open windows, with no boundary overlap."""
    if minutes <= 0:
        raise ValueError("Window duration must be positive.")
    validate_observations(frame, onset)
    windows = _available_windows(frame, onset, minutes)
    if windows is None:
        raise ValueError("The recording needs complete windows with at least 30 timestamps each.")
    return windows


def _available_windows(frame, onset, minutes):
    """An optional duration may have too few samples even when its endpoints fit."""
    times = frame.index
    duration = pd.Timedelta(minutes=minutes)
    start, stop = onset - duration, onset + duration
    if times[0] > start:
        return None
    if times[-1] < stop:
        # A regular half-open series ends one sampling interval before its stop.
        if len(times) < 2 or times[-1] + (times[1] - times[0]) != stop:
            return None
        if not ((times[1:] - times[:-1]) == times[1] - times[0]).all():
            return None
    left, middle, right = (times.searchsorted(t) for t in (start, onset, stop))
    if min(middle - left, right - middle) < 30:
        return None
    return frame.iloc[left:middle], frame.iloc[middle:right]


def bootstrap_median_change(
    reference: pd.Series,
    comparison: pd.Series,
    *,
    repetitions: int,
    block_rows: int,
    rng: np.random.Generator,
) -> tuple[float, float]:
    """95% moving-block interval for a raw median difference within one incident.

    Resample overlapping contiguous blocks separately from each period. Missing
    positions remain in their blocks. Intervals describe within-recording
    variation; they do not establish performance across independent failures.
    """
    if repetitions < 50 or block_rows < 1:
        raise ValueError("Use at least 50 bootstrap repetitions and positive block size.")
    medians = []
    for series in (reference, comparison):
        values = series.to_numpy(dtype=float, na_value=np.nan)
        if not np.isfinite(values).any():
            return np.nan, np.nan
        block = min(block_rows, max(1, len(values) // 2))
        count = (len(values) + block - 1) // block
        starts = rng.integers(0, len(values) - block + 1, size=(repetitions, count))
        indices = (starts[:, :, None] + np.arange(block)).reshape(repetitions, -1)
        samples = values[indices[:, : len(values)]]
        valid = np.isfinite(samples).any(axis=1)
        draws = np.full(repetitions, np.nan)
        draws[valid] = np.nanmedian(samples[valid], axis=1)
        medians.append(draws)
    differences = medians[1] - medians[0]
    finite = differences[np.isfinite(differences)]
    if not len(finite):
        return np.nan, np.nan
    low, high = np.quantile(finite, [0.025, 0.975])
    return float(low), float(high)


def window_statistics(reference: pd.DataFrame, comparison: pd.DataFrame) -> pd.DataFrame:
    """Describe raw changes; standardized shifts are effect descriptors, not RCA scores."""
    rows = []
    for metric in reference.columns:
        before = reference[metric].dropna().astype(float)
        after = comparison[metric].dropna().astype(float)
        component, family = metric_identity(metric)
        scale, policy = reference_scale(before)
        median_before, median_after = float(before.median()), float(after.median())
        change = median_after - median_before
        lower, upper = before.quantile([0.01, 0.99])
        tolerance = 32 * np.finfo(float).eps * max(1.0, abs(median_before))
        rows.append(
            {
                "metric": metric,
                "component": component,
                "family": family,
                "pre_observed": len(before),
                "post_observed": len(after),
                "pre_mean": before.mean(),
                "post_mean": after.mean(),
                "pre_median": median_before,
                "post_median": median_after,
                "pre_p95": before.quantile(0.95),
                "post_p95": after.quantile(0.95),
                "pre_std": before.std(),
                "post_std": after.std(),
                "median_change": change,
                "relative_median_change_percent": (
                    change / abs(median_before) * 100 if abs(median_before) > tolerance else np.nan
                ),
                "reference_scale": scale,
                "scale_policy": policy,
                "standardized_median_change": change / scale if np.isfinite(scale) else np.nan,
                "pre_zero_fraction": before.eq(0).mean(),
                "post_zero_fraction": after.eq(0).mean(),
                "pre_nonzero_count": int(before.ne(0).sum()),
                "post_nonzero_count": int(after.ne(0).sum()),
                "post_outside_reference_p01_p99_fraction": (
                    ((after < lower) | (after > upper)).mean()
                    if len(before) and len(after)
                    else np.nan
                ),
                "reference_lag1_pearson": (
                    reference[metric].autocorr() if before.nunique() > 1 else np.nan
                ),
            }
        )
    return pd.DataFrame(rows).set_index("metric")


def benchmark_coverage(index: pd.DataFrame) -> pd.DataFrame:
    """Summarize the local catalogue, without implying that all telemetry is loaded."""
    return (
        index.groupby(["suite", "dataset"], observed=True)
        .agg(
            catalogue_incidents=("case", "size"),
            incidents_with_logs=("has_logs", "sum"),
            incidents_with_traces=("has_traces", "sum"),
            min_metric_columns=("n_metrics", "min"),
            max_metric_columns=("n_metrics", "max"),
            min_duration_minutes=("duration_minutes", "min"),
            max_duration_minutes=("duration_minutes", "max"),
        )
        .reset_index()
    )


def analyse_incident(
    frame: pd.DataFrame,
    onset: pd.Timestamp,
    *,
    window_minutes: int = 10,
    bootstrap_reps: int = 500,
    block_seconds: int = 60,
    seed: int = 42,
) -> IncidentEDA:
    """Run the descriptive EDA with matched windows and a bounded bootstrap budget."""
    if bootstrap_reps < 50 or block_seconds <= 0:
        raise ValueError("Use at least 50 bootstrap repetitions and positive block duration.")
    reference, comparison = split_windows(frame, onset, window_minutes)
    primary = window_statistics(reference, comparison)
    statistics = primary.copy()
    statistics["full_missing_count"] = frame.isna().sum()
    statistics["full_unique_values"] = frame.nunique()
    statistics["full_min"] = frame.min()
    statistics["full_max"] = frame.max()
    statistics["full_negative_count"] = frame.lt(0).sum()
    statistics["full_constant"] = statistics.full_unique_values.eq(1)
    statistics["full_all_missing"] = statistics.full_missing_count.eq(len(frame))
    statistics["full_zero_fraction"] = frame.eq(0).where(frame.notna()).mean()
    previous = frame.shift()
    pair_available = frame.notna() & previous.notna()
    repeated = frame.eq(previous) & pair_available
    statistics["adjacent_equal_fraction"] = repeated.sum() / pair_available.sum().replace(0, np.nan)

    # First *confirmed reference excursion*, not an inferred root-cause timestamp.
    post_recording = frame.loc[frame.index >= onset]
    for metric in frame.columns:
        scale = statistics.loc[metric, "reference_scale"]
        baseline = statistics.loc[metric, "pre_median"]
        if np.isfinite(scale):
            excursion = (post_recording[metric] - baseline).abs() > 5 * scale
        else:
            excursion = pd.Series(False, index=post_recording.index)
        confirmed = excursion.rolling(10, min_periods=10).sum().eq(10)
        stamps = confirmed.index[confirmed]
        statistics.loc[metric, "first_post_excursion_confirmation_seconds"] = (
            (stamps[0] - onset).total_seconds() if len(stamps) else np.nan
        )

    interval = float(frame.index.to_series().diff().dt.total_seconds().median())
    # Report the same effective block size used by the resampler, even for short windows.
    block_rows = min(
        max(1, round(block_seconds / interval)), len(reference) // 2, len(comparison) // 2
    )
    top = statistics["standardized_median_change"].abs().dropna().nlargest(6).index
    statistics["bootstrap_delta_ci_low"] = np.nan
    statistics["bootstrap_delta_ci_high"] = np.nan
    rng = np.random.default_rng(seed)
    for metric in top:
        low, high = bootstrap_median_change(
            reference[metric],
            comparison[metric],
            repetitions=bootstrap_reps,
            block_rows=block_rows,
            rng=rng,
        )
        statistics.loc[metric, "bootstrap_delta_ci_low"] = low
        statistics.loc[metric, "bootstrap_delta_ci_high"] = high

    sensitivity_parts = []
    for minutes in sorted({5, 10, 20, window_minutes}):
        if minutes == window_minutes:
            table = primary.reset_index()
        else:
            windows = _available_windows(frame, onset, minutes)
            if windows is None:
                continue
            table = window_statistics(*windows).reset_index()
        table.insert(0, "window_minutes", minutes)
        sensitivity_parts.append(table)

    # Separate pre/post and differenced views to expose shared-step/trend confounding.
    correlations = {
        "reference_levels": reference.corr(method="spearman", min_periods=30),
        "comparison_levels": comparison.corr(method="spearman", min_periods=30),
        "reference_differences": reference.diff().corr(method="spearman", min_periods=30),
        "comparison_differences": comparison.diff().corr(method="spearman", min_periods=30),
    }
    pair_rows = []
    for period, matrix in correlations.items():
        positions = np.argwhere(np.triu(np.abs(matrix.to_numpy()) >= 0.9, k=1))
        for left, right in positions:
            pair_rows.append(
                {
                    "period": period,
                    "metric_a": matrix.index[left],
                    "metric_b": matrix.columns[right],
                    "spearman": matrix.iloc[left, right],
                }
            )
    strong_pairs = pd.DataFrame(pair_rows, columns=["period", "metric_a", "metric_b", "spearman"])
    return IncidentEDA(
        frame,
        onset,
        reference,
        comparison,
        statistics,
        pd.concat(sensitivity_parts, ignore_index=True),
        correlations,
        strong_pairs,
        window_minutes,
        bootstrap_reps,
        block_rows,
        seed,
    )
