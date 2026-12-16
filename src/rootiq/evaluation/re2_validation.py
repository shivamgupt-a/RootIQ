"""Predeclared RE2 validation rules. No telemetry or filesystem access."""

from fractions import Fraction

import numpy as np
import pandas as pd

BASELINE = "metrics"
CHALLENGER = "graph_no_logs"


def selection_rule(methods):
    return {
        "baseline": BASELINE,
        "challenger": CHALLENGER,
        "report_only": [m for m in methods if m not in (BASELINE, CHALLENGER)],
        "require_all": [
            "more_top_1_hits",
            "no_fewer_top_3_hits",
            "no_lower_mrr",
            "no_more_abstentions",
        ],
        "otherwise": BASELINE,
    }


def check_predictions(rankings, cases, assignments, methods):
    """Require paired blind outputs for the exact frozen validation cohort."""
    expected = {row["source_case"]: row for row in assignments}
    identifiers = {case["incident_id"] for case in cases}
    if (
        len(assignments) != 18
        or len(expected) != 18
        or any(row["partition"] != "validation" for row in assignments)
        or len(cases) != 18
        or len(identifiers) != 18
        or {c["source_case"] for c in cases} != expected.keys()
        or any(
            case.get(key) != value
            for case in cases
            for key, value in expected[case["source_case"]].items()
        )
    ):
        raise ValueError("Expected the 18 frozen RE2 validation assignments and unique IDs.")

    keys = ["incident_id", "service", "method"]
    if (
        rankings[keys].isna().any().any()
        or set(rankings.incident_id) != identifiers
        or set(rankings.method) != set(methods)
        or rankings.duplicated(keys).any()
        or not rankings.groupby(keys[:2]).size().eq(len(methods)).all()
    ):
        raise ValueError("Require one row per incident, service and method for paired evaluation.")
    scores = rankings.score
    if (
        not pd.api.types.is_numeric_dtype(scores)
        or pd.api.types.is_bool_dtype(scores)
        or not np.isfinite(scores.dropna()).all()
        or scores.lt(0).any()
    ):
        raise ValueError("Observed ranking scores must be finite and nonnegative.")
    # Zero or missing evidence is unranked. Give each tie its last occupied position.
    ranks = (
        scores.where(scores.gt(0))
        .groupby([rankings.incident_id, rankings.method])
        .rank(ascending=False, method="max")
    )
    if not ranks.astype("Float64").equals(rankings["rank"].astype("Float64")):
        raise ValueError("Ranks disagree with positive scores or the frozen tie rule.")


def _reciprocal_sum(group):
    # Compare like-sized cohorts exactly, without rounding MRR for display first.
    return sum((Fraction(1, int(rank)) for rank in group.root_rank.dropna()), Fraction())


def decide(results):
    """Apply the four safeguards to the paired incident results from the evaluator."""
    left, right = [
        results.loc[results.method.eq(method)].set_index("incident_id").sort_index()
        for method in (BASELINE, CHALLENGER)
    ]
    if len(left) != 18 or not left.index.is_unique or not left.index.equals(right.index):
        raise ValueError("Both candidates require the same 18 unique validation incidents.")
    checks = {
        "more_top_1_hits": bool(right.top_1.sum() > left.top_1.sum()),
        "no_fewer_top_3_hits": bool(right.top_3.sum() >= left.top_3.sum()),
        "no_lower_mrr": _reciprocal_sum(right) >= _reciprocal_sum(left),
        "no_more_abstentions": bool(right.abstained.sum() <= left.abstained.sum()),
    }
    return {"selected": CHALLENGER if all(checks.values()) else BASELINE, "checks": checks}
