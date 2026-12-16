"""The single validation-selected RE2 ranking rule and its blind batch contract."""

import pandas as pd

from rootiq.evaluation.re2 import matched_windows, metric_services
from rootiq.evaluation.re2_training import TRAINING_MINUTES
from rootiq.evaluation.re2_validation import BASELINE
from rootiq.ranking.fusion import metric_evidence, rank_evidence, service_evidence
from rootiq.ranking.temporal import TemporalConfig

FIELDS = ("service", "method", "available_signals", "score", "rank")


def predict_metrics(metrics, onset):
    """Reuse the validation windows and metric scoring with no log or trace inputs."""
    empty = metrics.index[:0]
    logs = pd.DataFrame({"time": empty})
    spans = pd.DataFrame({"start": empty, "end": empty})
    (_, before, _, _), (_, after, _, _) = matched_windows(
        metrics, logs, spans, onset, minutes=TRAINING_MINUTES
    )
    services = metric_services(metrics)
    details = metric_evidence(before, after, services, TemporalConfig().fusion)
    # Retain even services whose metric columns were entirely missing in both windows.
    inventory = pd.DataFrame(index=pd.Index(sorted(set(services.values())), name="service"))
    evidence = service_evidence(details, inventory, inventory)
    rankings = rank_evidence(evidence, BASELINE).assign(method=BASELINE)
    return {
        "rankings": rankings[list(FIELDS)],
        "service_evidence": evidence.reset_index(),
        "metric_evidence": details,
    }


def check_batch(rankings, inventory):
    """Require every expected (opaque incident ID, metric service) exactly once."""
    keys = ["incident_id", "service"]
    if (
        len(inventory) != 18
        or any(not services for services in inventory.values())
        or set(rankings.columns) != {"incident_id", *FIELDS}
        or not rankings.columns.is_unique
        or rankings[keys].isna().any().any()
        or rankings.duplicated(keys).any()
        or set(rankings.method) != {BASELINE}
        or set(rankings[keys].itertuples(index=False, name=None))
        != {(key, service) for key, services in inventory.items() for service in services}
    ):
        raise ValueError("Incomplete or unexpected RE2 test predictions.")
    scores = rankings.score
    if (
        not pd.api.types.is_numeric_dtype(scores)
        or pd.api.types.is_bool_dtype(scores)
        or not scores.dropna().between(0, 1).all()
        or rankings.available_signals.isna().any()
        or not rankings.available_signals.eq(scores.notna().astype(int)).all()
    ):
        raise ValueError("Invalid metric scores or signal counts.")
    ranks = (
        scores.where(scores.gt(0)).groupby(rankings.incident_id).rank(ascending=False, method="max")
    )
    if not ranks.astype("Float64").equals(rankings["rank"].astype("Float64")):
        raise ValueError("Ranks disagree with positive metric scores or the frozen tie rule.")
