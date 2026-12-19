"""Historical, metrics-only replay. Every event time is measured from the first sample."""

import re
from math import ceil

import numpy as np
import pandas as pd

from rootiq.data.validation import validate_observations
from rootiq.detection import DetectorConfig
from rootiq.diagnosis import WINDOW, diagnose
from rootiq.evaluation.re2 import metric_services
from rootiq.ranking.fusion import FusionConfig

# Transfer RE1's persistence and threshold, with the relative floor used in RE2.
DETECTOR = DetectorConfig(threshold=12, persistence_bins=6)
FLOOR = FusionConfig().relative_scale_floor
BIN = DETECTOR.bin_seconds
REFERENCE = 240
SUPPORT = BIN * DETECTOR.persistence_bins
COOLDOWN = 60
FIRST_CHECK = REFERENCE + SUPPORT
SECOND = pd.Timedelta(seconds=1)


def replay_protocol():
    """Describe the replay settings shared by the archive writer and API reader."""
    return {
        "reference_s": REFERENCE,
        "bin_s": BIN,
        "support_s": SUPPORT,
        "cooldown_s": COOLDOWN,
        "diagnosis_window_s": WINDOW,
        "threshold": DETECTOR.threshold,
        "minimum_reference_bins": DETECTOR.min_reference_bins,
        "minimum_coverage": DETECTOR.min_bin_coverage,
        "relative_floor": FLOOR,
    }


def _thresholds(reference):
    """Vectorized reference_scale for rows with at least 24 valid bin medians."""
    center = np.nanmedian(reference, axis=1)
    tol = 32 * np.finfo(float).eps * np.maximum(1, abs(center))
    scale = 1.4826 * np.nanmedian(abs(reference - center[:, None]), axis=1)
    fallback = scale <= tol
    if fallback.any():
        # The dense path partitions all rows together instead of scanning one at a time.
        rows = reference[fallback]
        quantile = np.nanquantile if np.isnan(rows).any() else np.quantile
        q1, q3 = quantile(rows, [0.25, 0.75], axis=1)
        scale[fallback] = (q3 - q1) / 1.349
    fallback = scale <= tol
    if fallback.any():
        scale[fallback] = np.nanstd(reference[fallback], axis=1, ddof=1)
    # A constant zero reference must still clear floating-point roundoff.
    return center, DETECTOR.threshold * np.maximum.reduce([scale, FLOOR * abs(center), tol])


def _checks(medians, support=SUPPORT):
    """Yield one check per observed closed bin. Missing bins break consecutive runs."""
    ends = medians.index.to_numpy()
    first = REFERENCE + support
    candidates = ends[ends >= first]
    # Unobserved positions map to -1, the appended all-missing row. A long outage
    # never allocates a dense matrix covering every second of the gap.
    values = np.vstack(
        [medians.to_numpy(dtype=float, na_value=np.nan), np.full(len(medians.columns), np.nan)]
    )
    offsets = np.arange(first - BIN, -1, -BIN)
    for start in range(0, len(candidates), 64):
        batch = candidates[start : start + 64]
        positions = medians.index.get_indexer((batch[:, None] - offsets).ravel())
        windows = values[positions.reshape(len(batch), -1)].transpose(0, 2, 1)
        history = windows[:, :, : REFERENCE // BIN]
        recent = windows[:, :, REFERENCE // BIN :]
        valid = (np.isfinite(history).sum(axis=2) >= DETECTOR.min_reference_bins) & np.isfinite(
            recent
        ).all(axis=2)
        centers = np.full(valid.shape, np.nan)
        thresholds = np.full_like(centers, np.nan)
        if valid.any():
            centers[valid], thresholds[valid] = _thresholds(history[valid])
        shifts = recent - centers[:, :, None]
        positive = shifts.min(axis=2) > thresholds
        negative = shifts.max(axis=2) < -thresholds
        for i, end in enumerate(batch):
            signals = {}
            for j in np.flatnonzero(positive[i] | negative[i]):
                signals[medians.columns[j]] = {
                    "direction": "up" if positive[i, j] else "down",
                    "reference_median": float(centers[i, j]),
                    "threshold": float(thresholds[i, j]),
                    "bin_medians": recent[i, j].tolist(),
                }
            yield int(end), int(valid[i].sum()), signals


def _detect(rows, support=SUPPORT):
    """Apply transition and cooldown rules after checking each metric's threshold."""
    checks, alerts = [], []
    previous, last = {}, -BIN
    for end, eligible, signals in rows:
        if end != last + BIN:
            previous = {}
        fresh = {
            metric: row
            for metric, row in signals.items()
            if previous.get(metric) != row["direction"]
        }
        previous = {metric: row["direction"] for metric, row in signals.items()}
        last = end
        checks.append({"second": end, "eligible": eligible, "confirmed": len(signals)})
        if not fresh or (alerts and end - alerts[-1]["second"] < COOLDOWN):
            continue
        alerts.append(
            {
                "kind": "alert",
                "alert_id": f"A{len(alerts) + 1:03}",
                "second": end,
                "estimated_onset_s": end - support,
                "diagnosis_due_s": end - support + WINDOW,
                "signals": fresh,
            }
        )
    return checks, alerts


def _prepare(incident_id, metrics, cutoff=None):
    """Validate one prefix and compute its closed bins once for all comparisons."""
    if not isinstance(incident_id, str) or not re.fullmatch(r"inc_[0-9a-f]{32}", incident_id):
        raise ValueError("Expected an opaque incident ID.")
    if not isinstance(metrics, pd.DataFrame) or not isinstance(metrics.index, pd.DatetimeIndex):
        raise ValueError("Expected a timestamped metrics frame.")
    if metrics.index.tz is None or metrics.index.hasnans:
        raise ValueError("Expected timezone-aware metric timestamps without NaT.")
    if cutoff is not None:
        cutoff = pd.Timestamp(cutoff)
        if cutoff.tzinfo is None:
            raise ValueError("The replay cutoff must include a timezone.")
        metrics = metrics.loc[metrics.index <= cutoff]
    if metrics.empty:
        raise ValueError("No observations available for replay.")
    start = metrics.index[0]
    validate_observations(metrics, start)
    metric_services(metrics)
    times = metrics.index - start
    if (times % SECOND != pd.Timedelta(0)).any():
        raise ValueError("Expected one-second telemetry with optional gaps.")
    elapsed = times // SECOND
    clock = int(elapsed[-1] if cutoff is None else (cutoff - start) // SECOND)
    # A sample at the right boundary closes the preceding bin and belongs to the next.
    groups = metrics.groupby((elapsed // BIN + 1) * BIN)
    medians = groups.median().where(groups.count() >= ceil(BIN * DETECTOR.min_bin_coverage))
    return metrics, elapsed, clock, medians.loc[medians.index <= clock]


def _timeline(incident_id, metrics, elapsed, clock, checks, alerts, *, cache=None):
    """An optional diagnosis cache belongs to just one recording and clock."""
    start = metrics.index[0]
    events = list(alerts)
    for alert in alerts:
        # The original scorer requires a timestamp at or beyond the exclusive end.
        # For a gap, wait for the first actual observation that confirms coverage.
        stop = int(elapsed.searchsorted(alert["diagnosis_due_s"]))
        if stop == len(metrics):
            break
        onset = start + alert["estimated_onset_s"] * SECOND
        # Retain the last tick at or before the left boundary for the coverage check.
        left = int(elapsed.searchsorted(alert["estimated_onset_s"] - WINDOW, side="right")) - 1
        result = cache.get(onset) if cache is not None else None
        if result is None:
            result = diagnose(incident_id, metrics.iloc[left : stop + 1], onset)
            result["limitations"] = (
                "Windows use an estimated onset. A leading service is a hypothesis. "
                "Scores measure relative changes and do not establish causation."
            )
            if cache is not None:
                cache[onset] = result
        events.append(
            {
                "kind": "diagnosis",
                "alert_id": alert["alert_id"],
                "second": int(elapsed[stop]),
                "result": result,
            }
        )
    return {
        "incident_id": incident_id,
        "duration_s": clock,
        "metrics": len(metrics.columns),
        "checks": checks,
        "events": sorted(events, key=lambda event: event["second"]),
    }


def replay(incident_id, metrics, *, cutoff=None):
    """Replay a 1 Hz recording with gaps up to an optional inclusive, timezone-aware cutoff.

    An alert never carries its later diagnosis. Replaying a shorter prefix produces
    exactly the checks and events available by that cutoff. Without a cutoff,
    the last observation sets the clock.
    """
    metrics, elapsed, clock, medians = _prepare(incident_id, metrics, cutoff)
    checks, alerts = _detect(_checks(medians))
    return _timeline(incident_id, metrics, elapsed, clock, checks, alerts)
