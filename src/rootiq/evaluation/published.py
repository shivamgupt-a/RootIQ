"""Service-level adapters for RCAEval 1.0.0 N-Sigma and BARO metric ranking."""

import numpy as np
import pandas as pd
from sklearn.preprocessing import RobustScaler, StandardScaler

from rootiq.detection.statistical import json_safe_records
from rootiq.diagnosis import MIN_SAMPLES, WINDOW
from rootiq.evaluation.re2 import metric_services
from rootiq.evaluation.re2_test import predict_metrics
from rootiq.ranking.fusion import order_candidates

SCALERS = {"N-Sigma": StandardScaler, "BARO": RobustScaler}
METHODS = ("RootIQ", *SCALERS, "N-Sigma (filtered)", "BARO (filtered)")


def metric_peaks(before, after, *, filtered=False):
    """Maximum signed standardized observation. Fit only on pre-onset samples."""
    valid = (before.count() >= MIN_SAMPLES) & (after.count() >= MIN_SAMPLES)
    if filtered:
        # RCAEval 1.0.0 io/time_series.py applies drop_constant separately on each side.
        valid &= before.ne(before.iloc[0]).any() & after.ne(after.iloc[0]).any()
    names = valid.index[valid]
    if names.empty:
        return pd.DataFrame(columns=list(SCALERS), dtype=float)
    units = np.where(names.str.endswith("_mem") & filtered, 1e6, 1.0)
    reference = before[names].to_numpy(dtype=float, na_value=np.nan) / units
    observed = after[names].to_numpy(dtype=float, na_value=np.nan) / units
    peaks = {}
    for method, scaler in SCALERS.items():
        normalized = scaler().fit(reference).transform(observed)
        peaks[method] = np.nanmax(normalized, axis=0)
        if not np.isfinite(peaks[method]).all():
            raise ValueError("Nonfinite published ranking score.")
    return pd.DataFrame(peaks, index=names)


def rank_window(frame, onset, root_rows=None):
    """Compare identical half-open windows. Reuse the original replay ranks when available."""
    span = pd.Timedelta(seconds=WINDOW)
    if frame.index.min() > onset - span or frame.index.max() < onset + span:
        raise ValueError("Incomplete benchmark window.")
    before = frame.loc[(frame.index >= onset - span) & (frame.index < onset)]
    after = frame.loc[(frame.index >= onset) & (frame.index < onset + span)]
    mapping = metric_services(frame)
    inventory = pd.Index(sorted(set(mapping.values())), name="service")
    if root_rows is None:
        root_rows = json_safe_records(predict_metrics(frame, onset)["rankings"])
    if len(root_rows) != len(inventory) or {r["service"] for r in root_rows} != set(inventory):
        raise ValueError("RootIQ inventory disagrees with benchmark input.")
    result = {"RootIQ": {r["service"]: r["rank"] for r in root_rows}}
    for filtered in (False, True):
        peaks = metric_peaks(before, after, filtered=filtered)
        services = peaks.groupby([mapping[c] for c in peaks.index]).max() if len(peaks) else peaks
        services = services.reindex(inventory)
        for method in SCALERS:
            table = order_candidates(services[[method]].rename(columns={method: "score"}))
            label = method + (" (filtered)" if filtered else "")
            result[label] = {r["service"]: r["rank"] for r in json_safe_records(table)}
    return result


def rank_alerts(frame, run):
    """Score every available diagnosis before the evaluation harness can choose a match."""
    alerts = {a["alert_id"]: a for a in run["events"] if a["kind"] == "alert"}
    rankings = {}
    for event in run["events"]:
        if event["kind"] != "diagnosis":
            continue
        key = event["alert_id"]
        onset = frame.index[0] + pd.Timedelta(seconds=alerts[key]["estimated_onset_s"])
        cutoff = frame.index[0] + pd.Timedelta(seconds=event["second"])
        rankings[key] = rank_window(frame.loc[:cutoff], onset, event["result"]["services"])
    return rankings


def outcome(ranks, service):
    if ranks is None:
        return {"rank": None, "status": "no_diagnosis"}
    positives = [r for r in ranks.values() if r is not None]
    if not positives:
        status = "abstained"
    else:
        status = "tied" if min(positives) > 1 else "ranked"
    return {"rank": ranks.get(service), "status": status}


def summarize(rows):
    """Always count every recording, including misses, unranked roots and abstentions."""
    if not rows:
        raise ValueError("Empty cohort.")
    ranks = [row["rank"] for row in rows if row["rank"] is not None]
    return {
        "n": len(rows),
        **{f"top_{k}": sum(rank <= k for rank in ranks) for k in (1, 3, 5)},
        "mrr": round(sum(1 / rank for rank in sorted(ranks)) / len(rows), 6),
        **{
            key: sum(r["status"] == key for r in rows)
            for key in ("no_diagnosis", "abstained", "tied")
        },
        "rootiq_only": sum(r["rootiq_rank"] == 1 and r["rank"] != 1 for r in rows),
        "method_only": sum(r["rootiq_rank"] != 1 and r["rank"] == 1 for r in rows),
    }
