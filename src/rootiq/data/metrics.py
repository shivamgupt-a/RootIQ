"""Read RCAEval Parquet metrics while preserving unobserved values."""

from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from pandas.api.types import is_bool_dtype, is_numeric_dtype


def load_metrics(path: Path, *, observation_end: str | pd.Timestamp | None = None) -> pd.DataFrame:
    """Return numeric measurements indexed by UTC time, without imputation.

    Timestamps must be finite Unix seconds. Duplicate timestamps are rejected
    because resolving conflicting measurements needs an explicit source policy.
    A supplied cutoff is inclusive and must identify a timezone.
    """
    frame = pd.read_parquet(path)
    if frame.empty or "time" not in frame.columns or len(frame.columns) < 2:
        raise ValueError("Expected a nonempty time column and at least one metric.")
    if not frame.columns.is_unique:
        raise ValueError("Duplicate column names are not supported.")
    if not all(isinstance(column, str) and column for column in frame.columns):
        raise ValueError("Metric column names must be nonempty strings.")

    raw_time = frame["time"]
    if not is_numeric_dtype(raw_time) or is_bool_dtype(raw_time):
        raise ValueError("time must contain numeric Unix seconds.")
    if raw_time.isna().any() or not np.isfinite(raw_time.to_numpy(dtype=float)).all():
        raise ValueError("Timestamps must be finite and nonmissing.")

    try:
        timestamps = pd.to_datetime(raw_time, unit="s", utc=True, errors="raise")
    except (ValueError, OverflowError) as error:
        raise ValueError("Invalid Unix-second timestamps.") from error
    if timestamps.isna().any():
        raise ValueError("Invalid Unix-second timestamps.")
    if observation_end is not None:
        cutoff = pd.Timestamp(observation_end)
        if cutoff.tzinfo is None:
            raise ValueError("observation_end must include a timezone.")
        # Duplicate times and bad readings outside the requested prefix must
        # have no effect on a replay at an earlier time.
        selected = timestamps <= cutoff.tz_convert("UTC")
        frame = frame.loc[selected]
        timestamps = timestamps.loc[selected]
        if frame.empty:
            raise ValueError("No observations exist at or before the cutoff.")
    if timestamps.duplicated().any():
        raise ValueError("Duplicate timestamps require an explicit resolution policy.")

    values = frame.drop(columns="time")
    for name in values.columns:
        column = values[name]
        if not is_numeric_dtype(column) or is_bool_dtype(column):
            raise ValueError(f"Metric {name!r} must be numeric.")
        observed = column.dropna().to_numpy(dtype=float)
        if not np.isfinite(observed).all():
            raise ValueError(f"Metric {name!r} contains infinite values.")

    values.index = pd.DatetimeIndex(timestamps, name="time")
    return values.sort_index()


def summarize_metrics(frame: pd.DataFrame) -> dict[str, Any]:
    """Describe coverage and each series' observed cadence, without fault labels."""
    if frame.empty:
        raise ValueError("Cannot summarize an empty observation window.")

    metric_details = {}
    for name in frame.columns:
        observed = frame[name].dropna()
        intervals = observed.index.to_series().diff().dt.total_seconds().dropna()
        metric_details[name] = {
            "dtype": str(frame[name].dtype),
            "observed_count": len(observed),
            "missing_count": int(frame[name].isna().sum()),
            "missing_fraction": float(frame[name].isna().mean()),
            "observed_median_interval_seconds": (
                float(intervals.median()) if not intervals.empty else None
            ),
            "constant_when_observed": observed.nunique() <= 1 if len(observed) else None,
        }
    return {
        "n_timestamps": len(frame),
        "n_metrics": len(frame.columns),
        "time_start": frame.index.min().isoformat(),
        "time_end": frame.index.max().isoformat(),
        "duration_seconds": (frame.index.max() - frame.index.min()).total_seconds(),
        "memory_bytes": int(frame.memory_usage(index=True, deep=True).sum()),
        "metrics": metric_details,
    }
