"""Normalize RCAEval span timing and reconstruct directly recorded call edges."""

import pandas as pd
from pandas.api.types import is_integer_dtype

TRACE_COLUMNS = [
    "traceID",
    "spanID",
    "parentSpanID",
    "serviceName",
    "startTimeMillis",
    "startTime",
    "duration",
    "statusCode",
]


def normalize_spans(frame: pd.DataFrame) -> pd.DataFrame:
    """Use the precise epoch start and recorded duration, both in microseconds."""
    spans = frame[TRACE_COLUMNS]
    required = ["traceID", "spanID", "serviceName", "startTimeMillis", "startTime", "duration"]
    if spans[required].isna().any().any() or not all(
        is_integer_dtype(spans[name]) for name in ["startTime", "startTimeMillis", "duration"]
    ):
        raise ValueError("RE2 spans require observed identifiers and integer timing fields.")
    if any(
        spans[name].str.strip().eq("").any() for name in ("traceID", "spanID", "serviceName")
    ) or (spans.duplicated(["traceID", "spanID"]).any()):
        raise ValueError("Span identities must be complete and unique within each trace.")
    if (
        not spans.startTime.floordiv(1000).eq(spans.startTimeMillis).all()
        or spans.duration.lt(0).any()
    ):
        raise ValueError("Span timing disagrees with the microsecond schema.")
    start = pd.to_datetime(spans.startTime, unit="us", utc=True)
    end = start + pd.to_timedelta(spans.duration, unit="us")
    parent = spans.parentSpanID.mask(spans.parentSpanID.isin(["", "0", "0000000000000000"]))
    if parent.eq(spans.spanID).any():
        raise ValueError("A span cannot be its own parent.")
    return pd.DataFrame(
        {
            "trace_id": spans.traceID,
            "span_id": spans.spanID,
            "parent_span_id": parent,
            "service": spans.serviceName,
            "start": start,
            "end": end,
            "duration_us": spans.duration,
            "status_code": spans.statusCode.astype("Int64"),
        }
    )


def parent_links(spans: pd.DataFrame, *, with_timing: bool = False) -> pd.DataFrame:
    """Join within a trace and preserve unresolved parent references for the audit."""
    parent_fields = ["trace_id", "span_id", "service"]
    child_fields = ["trace_id", "parent_span_id", "service", "duration_us", "status_code"]
    if with_timing:
        parent_fields.extend(["duration_us", "end"])
        child_fields.append("end")
    parents = spans[parent_fields].rename(
        columns={
            "span_id": "parent_span_id",
            "service": "caller",
            "duration_us": "parent_duration_us",
            "end": "parent_end",
        }
    )
    children = spans.loc[spans.parent_span_id.notna(), child_fields].rename(
        columns={"service": "callee", "end": "child_end"}
    )
    return children.merge(
        parents, on=["trace_id", "parent_span_id"], how="left", validate="many_to_one"
    )


def span_activity(spans: pd.DataFrame, keys: list[str]) -> pd.DataFrame:
    """Aggregate observed statuses without treating unknown spans as successes."""
    # With a float column, NaN != 0 is True. Preserve missing codes before comparison.
    spans = spans.assign(error=spans.status_code.astype("Int64").ne(0).astype("Int64"))
    grouped = spans.groupby(keys, sort=True)
    result = grouped.agg(
        spans=("duration_us", "size"),
        status_known=("status_code", "count"),
        p95_duration_us=("duration_us", lambda series: series.quantile(0.95)),
    )
    result["error_spans"] = grouped["error"].sum(min_count=1)
    result["error_rate_known"] = result.error_spans / result.status_known.where(
        result.status_known.gt(0)
    )
    result["p95_duration_ms"] = result.pop("p95_duration_us") / 1000
    return result.reset_index()
