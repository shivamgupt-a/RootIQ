"""Deterministic ranking and alert-budget rules for validation."""

from math import floor

import pandas as pd


def select_candidate(results: pd.DataFrame, plan: dict) -> tuple[pd.DataFrame, str]:
    """Return best-first candidates and whether the winner meets the alert budget."""
    default = results.loc[results.candidate.eq("statistical/default")].iloc[0]
    allowed_alerts = floor(default.incidents * plan["alert_budget_fraction"])
    min_top3 = max(0, default.root_top3 - plan["max_top3_hits_lost_vs_default_statistical"])
    results = results.assign(
        passes_alert_budget=results.checks_with_alerts.le(allowed_alerts),
        passes_top3_floor=results.root_top3.ge(min_top3),
    )
    quality = results.loc[results.passes_top3_floor]
    eligible = quality.loc[quality.passes_alert_budget]
    if not eligible.empty:
        priority = ["root_first", "mrr", "checks_with_alerts", "alerted_bins", "candidate"]
        winner = eligible.sort_values(priority, ascending=[False, False, True, True, True])
        status = "within_budget"
    else:
        priority = ["checks_with_alerts", "alerted_bins", "root_first", "mrr", "candidate"]
        winner = quality.sort_values(priority, ascending=[True, True, False, False, True])
        status = "fallback_over_budget"
    return results.assign(selected=results.candidate.eq(winner.iloc[0].candidate)), status
