"""Input checks for callers that supply in-memory telemetry directly."""

from datetime import datetime

import numpy as np
import pandas as pd
from pandas.api.types import is_bool_dtype, is_complex_dtype, is_numeric_dtype


def validate_observations(frame: pd.DataFrame, onset: datetime) -> None:
    """Reject ambiguous time axes and invalid signals before counting observations."""
    if not isinstance(onset, datetime) or pd.isna(onset) or onset.tzinfo is None:
        raise ValueError("Expected a timezone-aware onset.")
    if not isinstance(frame, pd.DataFrame) or frame.empty:
        raise ValueError("Expected a nonempty metrics DataFrame.")
    times = frame.index
    if not isinstance(times, pd.DatetimeIndex) or times.tz is None or times.hasnans:
        raise ValueError("Expected timezone-aware metric timestamps without NaT.")
    if not times.is_unique or not times.is_monotonic_increasing:
        raise ValueError("Metric timestamps must be unique and in increasing order.")
    if not frame.columns.is_unique or any(
        not isinstance(name, str) or not name.strip() for name in frame.columns
    ):
        raise ValueError("Expected unique, nonempty metric names.")
    for name, series in frame.items():
        dtype = series.dtype
        if not is_numeric_dtype(dtype) or is_bool_dtype(dtype) or is_complex_dtype(dtype):
            raise ValueError(f"Expected real numeric observations for {name}.")
        if np.isinf(series.to_numpy(dtype=float, na_value=np.nan)).any():
            raise ValueError(f"Infinite observations in {name}.")
