"""Service evidence from two equal, disjoint windows of blind RE2 telemetry."""

from dataclasses import dataclass
from itertools import combinations

import numpy as np
import pandas as pd

from rootiq.data.traces import span_activity
from rootiq.preprocessing.statistics import reference_scale

SIGNALS = ("metrics", "logs", "traces")
METHODS = {
    **{"_".join(pair): pair for size in (1, 2) for pair in combinations(SIGNALS, size)},
    "fixed": SIGNALS,
    "available": SIGNALS,
}


@dataclass(frozen=True)
class FusionConfig:
    """Initial heuristics for 180-second windows of 1 Hz RE2 metrics."""

    min_metric_samples: int = 120
    min_events: int = 30
    recurring_template_count: int = 5
    relative_scale_floor: float = 0.05
    scale_multiplier: float = 3.0
    event_deadband: float = 0.20

    def __post_init__(self):
        for n in (self.min_metric_samples, self.min_events, self.recurring_template_count):
            if type(n) is not int or n < 2:
                raise ValueError("Evidence thresholds require at least two observations.")
        if not 0 <= self.event_deadband < 1 or not 0 < self.relative_scale_floor <= 1:
            raise ValueError("Invalid relative evidence threshold.")
        if not np.isfinite(self.scale_multiplier) or self.scale_multiplier <= 0:
            raise ValueError("The scale multiplier must be positive and finite.")


def metric_evidence(before, after, services, config):
    """Measure sustained changes relative to noise in the reference window only."""
    rows = []
    for name, service in sorted(services.items()):
        first, second = before[name].dropna(), after[name].dropna()
        if first.empty and second.empty:
            continue
        center = float(first.median()) if len(first) else np.nan
        current = float(second.median()) if len(second) else np.nan
        scale, policy = reference_scale(first)
        threshold = score = np.nan
        if min(len(first), len(second)) >= config.min_metric_samples:
            # A relative floor prevents near-constant readings magnifying tiny changes.
            noise = 0.0 if policy == "constant_reference" else scale
            threshold = config.scale_multiplier * max(
                noise, abs(center) * config.relative_scale_floor
            )
            shift = abs(current - center)
            score = 1 - threshold / shift if shift > threshold else 0.0
        rows.append(
            (
                service,
                name,
                len(first),
                len(second),
                center,
                current,
                policy,
                scale,
                threshold,
                score,
            )
        )
    return pd.DataFrame(
        rows,
        columns=[
            "service",
            "metric",
            "before_samples",
            "after_samples",
            "before_median",
            "after_median",
            "scale_policy",
            "reference_scale",
            "threshold",
            "metric_score",
        ],
    )


def _above_deadband(change, config):
    return (change - config.event_deadband).clip(lower=0) / (1 - config.event_deadband)


def log_evidence(before, after, config):
    """Compare message volume and template shares, pooling rare fingerprints."""
    counts = pd.concat(
        {
            period: frame.groupby(["service", "template_id"]).size()
            for period, frame in (("before", before), ("after", after))
        },
        axis=1,
    ).fillna(0)
    totals = counts.groupby(level="service").sum()
    eligible = totals.min(axis=1).ge(config.min_events)
    shares = counts.div(totals.replace(0, np.nan), level="service")
    delta = shares.after - shares.before
    recurring = counts.sum(axis=1).ge(config.recurring_template_count)
    # Total variation includes one residual bucket for all rare templates together.
    common = delta.where(recurring, 0).abs().groupby(level="service").sum()
    rare = delta.where(~recurring, 0).groupby(level="service").sum().abs()
    result = totals.add_suffix("_messages")
    result["template_distance"] = ((common + rare) / 2).clip(upper=1).where(eligible)
    result["volume_change"] = (1 - totals.min(axis=1) / totals.max(axis=1)).where(eligible)
    change = result[["template_distance", "volume_change"]].max(axis=1)
    result["logs"] = _above_deadband(change, config)
    return result


def trace_evidence(before, after, config):
    """Score latency increases and error-rate increases among known statuses."""
    first, second = [
        span_activity(frame, ["service"]).set_index("service").astype(float)
        for frame in (before, after)
    ]
    result = first.add_prefix("before_").join(second.add_prefix("after_"), how="outer")
    enough_spans = result.before_spans.ge(config.min_events) & result.after_spans.ge(
        config.min_events
    )
    enough_codes = result.before_status_known.ge(config.min_events) & result.after_status_known.ge(
        config.min_events
    )
    duration = result.after_p95_duration_ms
    rise = (1 - result.before_p95_duration_ms / duration.where(duration.gt(0))).clip(lower=0)
    result["latency_rise"] = rise.where(duration.ne(0), 0).where(enough_spans)
    result["error_rise"] = (
        (result.after_error_rate_known - result.before_error_rate_known)
        .clip(lower=0)
        .where(enough_codes)
    )
    latency = _above_deadband(result.latency_rise, config)
    result["traces"] = pd.concat([latency, result.error_rise], axis=1).max(axis=1)
    return result


def service_evidence(metrics, logs, traces):
    """Use exact service names. Preserve observed zero changes and unavailable sources."""
    strongest = (
        metrics.sort_values(["metric_score", "metric"], ascending=[False, True])
        .drop_duplicates("service")
        .set_index("service")
    )
    evidence = strongest[["metric_score"]].rename(columns={"metric_score": "metrics"})
    evidence["strongest_metric"] = strongest.metric.where(evidence.metrics.gt(0))
    evidence = evidence.join(logs, how="outer").join(traces, how="outer")
    return evidence.sort_index()


def rank_evidence(evidence: pd.DataFrame, method: str) -> pd.DataFrame:
    """Average comparable signals. Keep a fixed-denominator control for comparison."""
    if method not in METHODS:
        raise ValueError("Unknown evidence combination.")
    scores = evidence[list(METHODS[method])].astype(float)
    if not scores.index.is_unique or ((scores < 0) | (scores > 1)).any().any():
        raise ValueError("Expected unique services and evidence scores in [0, 1].")
    count = scores.count(axis=1)
    denominator = len(SIGNALS) if method == "fixed" else count.where(count.gt(0))
    contributions = scores.div(denominator, axis="index")
    result = contributions.reindex(columns=SIGNALS).add_suffix("_contribution")
    result["available_signals"] = count
    result["score"] = contributions.sum(axis=1, min_count=1)
    return order_candidates(result)


def order_candidates(result: pd.DataFrame) -> pd.DataFrame:
    """Rank positive scores only, evaluating a tie at its last occupied position."""
    result = result.rename_axis("service").reset_index()
    positive = result.score.where(result.score.gt(0))
    result["rank"] = positive.rank(method="max", ascending=False).astype("Int64")
    return result.sort_values(["score", "service"], ascending=[False, True], ignore_index=True)
