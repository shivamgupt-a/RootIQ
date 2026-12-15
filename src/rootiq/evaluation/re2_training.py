"""Comparable, label-free telemetry summaries for RE2 training incidents."""

import pandas as pd

from rootiq.evaluation.re2 import matched_windows, metric_services, service_activity

TRAINING_MINUTES = 3


def training_windows(metrics, logs, spans, onset):
    """Measure per-period availability without borrowing observations from other periods."""
    services = metric_services(metrics)
    periods = matched_windows(metrics, logs, spans, onset, minutes=TRAINING_MINUTES)
    windows, activity, measurements = [], [], []
    for period, observed, messages, completed in periods:
        inventory = sorted(set(services.values()) | set(messages.service) | set(completed.service))
        table, _ = service_activity(observed, messages, completed, services, inventory)
        observed_by_service = observed.notna().T.groupby(services).any().T
        metric_seconds = observed_by_service.groupby(observed.index.floor("s")).any()
        log_seconds = messages.time.dt.floor("s")
        span_seconds = completed.start.dt.floor("s")
        table["metric_seconds"] = metric_seconds.sum().astype("Int64")
        table["log_seconds"] = log_seconds.groupby(messages.service).nunique().astype("Int64")
        table["span_start_seconds"] = (
            span_seconds.groupby(completed.service).nunique().astype("Int64")
        )
        table["has_metrics"] = table.metric_seconds.fillna(0).gt(0)
        table["has_logs"] = table.messages.notna()
        table["has_spans"] = table.spans.notna()
        table["has_all_three"] = table.has_metrics & table.has_logs & table.has_spans
        activity.append(table.reset_index().assign(period=period))

        values = pd.DataFrame(
            {
                "observations": observed.count(),
                "median": observed.median(),
                "p95": observed.quantile(0.95),
            }
        )
        values["service"] = values.index.map(services)
        measurements.append(values.rename_axis("metric").reset_index().assign(period=period))
        windows.append(
            {
                "period": period,
                "metric_rows": len(observed),
                "metric_seconds": int(metric_seconds.any(axis=1).sum()),
                "messages": len(messages),
                "log_seconds": log_seconds.nunique(),
                "spans": len(completed),
                "span_start_seconds": span_seconds.nunique(),
                "status_missing": int(completed.status_code.isna().sum()),
                "services_with_metrics": int(table.has_metrics.sum()),
                "services_with_logs": int(table.has_logs.sum()),
                "services_with_spans": int(table.has_spans.sum()),
                "services_with_all_three": int(table.has_all_three.sum()),
            }
        )
    return {
        "windows": pd.DataFrame(windows),
        "service_activity": pd.concat(activity, ignore_index=True),
        "metric_activity": pd.concat(measurements, ignore_index=True),
    }
