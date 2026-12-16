"""One-hop ranking with metric changes and caller latency on observed trace edges."""

from dataclasses import dataclass

import numpy as np
import pandas as pd

from rootiq.data.traces import parent_links
from rootiq.ranking.fusion import FusionConfig, order_candidates

# The last two comparisons isolate edge support when logs are unavailable.
GRAPH_METHODS = {
    "local": (True, None),
    "graph": (True, "graph_support"),
    "temporal_graph": (True, "temporal_support"),
    "graph_no_logs": (False, "graph_support"),
    "temporal_no_logs": (False, "temporal_support"),
}


@dataclass(frozen=True)
class TemporalConfig:
    fusion: FusionConfig = FusionConfig()
    bin_seconds: int = 10
    min_metric_samples_per_bin: int = 8
    min_calls_per_bin: int = 3
    persistence_bins: int = 2
    max_lag_seconds: int = 60
    log_weight: float = 0.25
    edge_weight: float = 0.25

    def __post_init__(self):
        for n in (
            self.bin_seconds,
            self.min_metric_samples_per_bin,
            self.min_calls_per_bin,
            self.persistence_bins,
            self.max_lag_seconds,
        ):
            if type(n) is not int or n <= 0:
                raise ValueError(
                    "Bin size, coverage, persistence and lag must be positive integers."
                )
        if self.min_metric_samples_per_bin > self.bin_seconds:
            raise ValueError("Metric coverage exceeds the 1 Hz sample count.")
        if not 0 <= self.log_weight <= 1 or not 0 <= self.edge_weight <= 1:
            raise ValueError("Support weights must lie in [0, 1].")


def call_samples(spans):
    """Keep one completed parent duration per trace, parent and distinct direct callee."""
    links = parent_links(spans, with_timing=True)
    calls = links.loc[links.caller.notna() & links.caller.ne(links.callee)].copy()
    # The relationship is visible only once both spans finish. A retry with the
    # same parent must not repeat the parent's duration or delay its first observation.
    calls["observed_at"] = calls.parent_end.where(
        calls.parent_end.ge(calls.child_end), calls.child_end
    )
    calls = calls.sort_values("observed_at").drop_duplicates(
        ["trace_id", "parent_span_id", "callee"]
    )
    calls["duration_ms"] = calls.parent_duration_us.astype(float) / 1000
    return calls[["caller", "callee", "observed_at", "duration_ms"]].reset_index(drop=True)


def _first_confirmation(condition, config):
    """Return the right boundary of the first sustained run, including gaps as breaks."""
    hits = condition.index[condition.fillna(False)].to_numpy()
    n = config.persistence_bins
    if len(hits) < n:
        return None
    ends = hits[n - 1 :]
    consecutive = ends[ends - hits[: len(ends)] == n - 1]
    return int(consecutive[0] + 1) * config.bin_seconds if len(consecutive) else None


def metric_confirmations(observed, details, evidence, config):
    """Time the strongest sustained change in each service's full-window metric evidence."""
    bins = observed.index // pd.Timedelta(seconds=config.bin_seconds)
    groups = observed.groupby(bins)
    medians = groups.median().where(groups.count().ge(config.min_metric_samples_per_bin))
    reference = details.set_index("metric")
    confirmations = {}
    for service, name in evidence.strongest_metric.dropna().items():
        feature = reference.loc[name]
        direction = np.sign(feature.after_median - feature.before_median)
        shift = direction * (medians[name] - feature.before_median)
        confirmations[service] = _first_confirmation(shift.gt(feature.threshold), config)
    return pd.Series(confirmations, index=evidence.index, dtype="Int64", name="metric_confirmed_s")


def _caller_change(before, after, config, seconds):
    """Compare median parent duration on one directed edge, in completed time bins."""
    count = config.fusion.min_events
    if min(len(before), len(after)) < count:
        return None, None
    baseline = before.duration_ms.median()
    current = after.duration_ms.median()
    threshold = baseline / (1 - config.fusion.event_deadband)
    if current <= threshold:
        return 0.0, None
    # Include a completion exactly at the final cutoff in the last bin.
    bins = (after.observed_at // pd.Timedelta(seconds=config.bin_seconds)).clip(
        upper=seconds // config.bin_seconds - 1
    )
    groups = after.groupby(bins).duration_ms
    changed = groups.median().gt(threshold) & groups.size().ge(config.min_calls_per_bin)
    return float(1 - threshold / current), _first_confirmation(changed, config)


def edge_evidence(before, after, evidence, config, *, seconds):
    """Audit the union of observed pairs. A directed call alone cannot supply support."""
    if seconds <= 0 or seconds % config.bin_seconds:
        raise ValueError("The observation period must contain whole bins.")
    key = ["caller", "callee"]
    if not after.observed_at.between(pd.Timedelta(0), pd.Timedelta(seconds=seconds)).all():
        raise ValueError("Call completion times must lie within the observation period.")
    first = {pair: group for pair, group in before.groupby(key)}
    second = {pair: group for pair, group in after.groupby(key)}
    empty = after.iloc[:0]
    rows = []
    for caller, callee in sorted(first.keys() | second.keys()):
        past = first.get((caller, callee), empty)
        active = second.get((caller, callee), empty)
        strength, symptom = _caller_change(past, active, config, seconds)
        metric = evidence.at[callee, "metrics"]
        change = evidence.at[callee, "metric_confirmed_s"]
        lag = int(symptom - change) if symptom is not None and pd.notna(change) else None
        support = 0.0
        if strength is None:
            status = "insufficient_calls"
        elif strength == 0:
            status = "no_sustained_slowdown"
        elif symptom is None:
            status = "no_caller_confirmation"
        elif pd.isna(metric) or metric <= 0:
            status = "no_local_metric_change"
        elif pd.isna(change):
            status = "no_callee_confirmation"
        else:
            support = config.edge_weight * min(metric, strength)
            if lag < 0:
                status = "caller_first"
            elif lag == 0:
                status = "same_bin"
            elif lag > config.max_lag_seconds:
                status = "lag_exceeds_limit"
            else:
                status = "supports_callee"
        rows.append(
            {
                "caller": caller,
                "callee": callee,
                "before_calls": len(past),
                "after_calls": len(active),
                "before_parent_ms": past.duration_ms.median() if len(past) else None,
                "after_parent_ms": active.duration_ms.median() if len(active) else None,
                "slowdown": strength,
                "callee_metric": evidence.at[callee, "strongest_metric"],
                "callee_confirmed_s": change,
                "caller_confirmed_s": symptom,
                "lag_s": lag,
                "status": status,
                "graph_support": support,
                "temporal_support": support if status == "supports_callee" else 0.0,
            }
        )
    return pd.DataFrame(
        rows,
        columns=[
            *key,
            "before_calls",
            "after_calls",
            "before_parent_ms",
            "after_parent_ms",
            "slowdown",
            "callee_metric",
            "callee_confirmed_s",
            "caller_confirmed_s",
            "lag_s",
            "status",
            "graph_support",
            "temporal_support",
        ],
    ).astype({"callee_confirmed_s": "Int64", "caller_confirmed_s": "Int64", "lag_s": "Int64"})


def rank_temporal(evidence, edges, config):
    """Compare local evidence, unordered graph support and strictly ordered support."""
    rankings = []
    for method, (use_logs, column) in GRAPH_METHODS.items():
        result = pd.DataFrame(index=evidence.index)
        result["metrics_contribution"] = evidence.metrics
        result["available_signals"] = evidence.metrics.notna().astype(int)
        result["logs_contribution"] = np.nan
        if use_logs:
            result["available_signals"] += evidence.logs.notna()
            result["logs_contribution"] = config.log_weight * np.minimum(
                evidence.metrics, evidence.logs
            )
        result["graph_contribution"] = 0.0
        result["supporting_caller"] = pd.Series(index=result.index, dtype="str")
        if column is not None and not edges.empty:
            # Only the strongest direct caller contributes. No iteration around cycles.
            best = (
                edges.loc[edges[column].gt(0)]
                .sort_values([column, "caller"], ascending=[False, True])
                .drop_duplicates("callee")
                .set_index("callee")
            )
            result["graph_contribution"] = best[column].reindex(result.index, fill_value=0.0)
            result["supporting_caller"] = best.caller
            result["available_signals"] += result.index.isin(
                edges.loc[edges.slowdown.notna(), "callee"]
            )
        # Logs and edges only corroborate measured changes. A missing metric stays missing.
        result["score"] = (
            evidence.metrics + result.logs_contribution.fillna(0) + result.graph_contribution
        )
        rankings.append(order_candidates(result).assign(method=method))
    return pd.concat(rankings, ignore_index=True)
