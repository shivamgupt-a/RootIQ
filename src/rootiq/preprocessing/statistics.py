"""Reference-only scale estimation shared by EDA and detection."""

import numpy as np
import pandas as pd


def reference_scale(series: pd.Series) -> tuple[float, str]:
    """Use MAD, IQR, then SD; keep constant references explicitly unscaled."""
    observed = series.dropna()
    if len(observed) < 2:
        return np.nan, "insufficient_reference"
    median = float(observed.median())
    tolerance = 32 * np.finfo(float).eps * max(1.0, abs(median))
    choices = (
        (1.4826 * float((observed - median).abs().median()), "MAD"),
        (float(observed.quantile(0.75) - observed.quantile(0.25)) / 1.349, "IQR"),
        (float(observed.std()), "SD_fallback"),
    )
    for scale, policy in choices:
        if np.isfinite(scale) and scale > tolerance:
            return scale, policy
    return np.nan, "constant_reference"
