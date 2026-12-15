"""Descriptive evidence for known-onset RE2 recordings. No model fitting or ranking."""

import pandas as pd

from rootiq.data.schema import metric_identity
from rootiq.data.traces import parent_links, span_activity
from rootiq.ranking.dependencies import DependencyGraph

PERIOD_MINUTES = 5
TRACE_ALIASES = {"frontendservice": "frontend"}


def metric_services(metrics: pd.DataFrame) -> dict[str, str]:
    """Recognize additional RE2 resource columns locally, leaving RE1 scoring frozen."""
    services = {}
    for column in metrics:
        component, family = metric_identity(column)
        if family != "unknown":
            services[column] = component
        elif column.endswith(("_diskio", "_socket")):
            services[column] = column.rsplit("_", 1)[0]
        else:
            raise ValueError(f"Unrecognized RE2 metric column {column!r}.")
    return services


def matched_windows(metrics, logs, spans, onset, *, minutes):
    """Yield half-open intervals and only spans completed by each interval's end."""
    width = pd.Timedelta(minutes=minutes)
    if metrics.index.min() > onset - width or metrics.index.max() < onset + width:
        raise ValueError("Metrics do not cover the RE2 comparison periods.")
    for period, start in (("before", onset - width), ("after", onset)):
        stop = start + width
        observed = metrics.loc[(metrics.index >= start) & (metrics.index < stop)]
        messages = logs.loc[logs.time.ge(start) & logs.time.lt(stop)]
        completed = spans.loc[spans.start.ge(start) & spans.start.lt(stop) & spans.end.le(stop)]
        yield period, observed, messages, completed


def service_activity(observed, messages, completed, services, inventory):
    """Keep missing service signals nullable and retain the recorded service names."""
    counts = messages.groupby(["service", "template_id"]).size().rename("messages")
    table = pd.DataFrame(index=pd.Index(inventory, name="service"))
    table["metric_columns_observed"] = (
        observed.notna().any().groupby(services).sum().astype("Int64")
    )
    table["messages"] = counts.groupby(level="service").sum().astype("Int64")
    table["templates"] = counts.groupby(level="service").size().astype("Int64")
    stats = span_activity(completed, ["service"]).set_index("service")
    return table.join(stats), counts


def period_evidence(metrics, logs, spans, onset):
    """Compare equally long periods using raw component names and completed spans."""
    services = metric_services(metrics)
    inventory = sorted(set(services.values()) | set(logs.service) | set(spans.service))
    activity, patterns = [], []
    windows = matched_windows(metrics, logs, spans, onset, minutes=PERIOD_MINUTES)
    for period, observed, messages, completed in windows:
        table, counts = service_activity(observed, messages, completed, services, inventory)
        patterns.append(counts.reset_index().assign(period=period))
        activity.append(table.reset_index().assign(period=period))
    return pd.concat(activity, ignore_index=True), pd.concat(patterns, ignore_index=True)


def recording_evidence(metrics, logs, spans, onset):
    """Keep recording-wide edge counts separate from the matched time periods."""
    links = parent_links(spans)
    calls = links.loc[links.caller.notna() & links.caller.ne(links.callee)]
    edges = span_activity(calls, ["caller", "callee"])
    activity, patterns = period_evidence(metrics, logs, spans, onset)
    summary = {
        "metric_rows": len(metrics),
        "metric_columns": len(metrics.columns),
        "messages": len(logs),
        "spans": len(spans),
        "status_known": int(spans.status_code.count()),
        "status_missing": int(spans.status_code.isna().sum()),
        "nonzero_status": int(spans.status_code.dropna().ne(0).sum()),
        "no_parent_id": int(spans.parent_span_id.isna().sum()),
        "unresolved_parents": int(links.caller.isna().sum()),
        "cross_service_children": len(calls),
        "direct_edges": len(edges),
    }
    return {
        "recordings": pd.DataFrame([summary]),
        "service_activity": activity,
        "log_patterns": patterns,
        "trace_edges": edges,
    }


def compare_edges(edges: pd.DataFrame, graph: DependencyGraph) -> pd.DataFrame:
    """Report the union so that both unobserved and unconfigured calls are visible."""
    reference = {(edge.caller, edge.callee): edge.line for edge in graph.edges}
    rows = []
    for mode, mapping in (("exact", {}), ("frontend_alias", TRACE_ALIASES)):
        pairs = edges.copy()
        for name in ("caller", "callee"):
            pairs[name] = pairs[name].replace(mapping)
        pairs = pairs.loc[pairs.caller.ne(pairs.callee)]
        groups = pairs.groupby(["caller", "callee"])
        counts = groups.spans.sum().to_dict()
        incidents = groups.incident_id.nunique().to_dict()
        for pair in sorted(reference.keys() | counts.keys()):
            rows.append(
                {
                    "comparison": mode,
                    "caller": pair[0],
                    "callee": pair[1],
                    "in_reference": pair in reference,
                    "manifest_line": reference.get(pair),
                    "incidents_observed": incidents.get(pair, 0),
                    "cross_service_children": counts.get(pair, 0),
                }
            )
    result = pd.DataFrame(rows)
    result["manifest_line"] = result.manifest_line.astype("Int64")
    return result
