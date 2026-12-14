"""Check alert-budget, ranking-quality and fallback decisions."""

import pandas as pd

from rootiq.evaluation.selection import select_candidate


def test_selection_respects_quality_floor_and_alert_budget():
    columns = [
        "candidate",
        "incidents",
        "root_first",
        "root_top3",
        "mrr",
        "checks_with_alerts",
        "alerted_bins",
    ]
    results = pd.DataFrame(
        [
            ("statistical/default", 25, 18, 22, 0.8, 20, 100),
            ("below_floor", 25, 19, 18, 0.8, 5, 10),
            ("over_budget", 25, 19, 22, 0.8, 11, 30),
            ("within_budget", 25, 16, 19, 0.7, 10, 32),
        ],
        columns=columns,
    )
    plan = {"alert_budget_fraction": 0.4, "max_top3_hits_lost_vs_default_statistical": 3}
    selected, status = select_candidate(results, plan)
    assert status == "within_budget"
    assert selected.loc[selected.selected, "candidate"].item() == "within_budget"
    fallback, status = select_candidate(results.iloc[:-1], plan)
    assert status == "fallback_over_budget"
    assert fallback.loc[fallback.selected, "candidate"].item() == "over_budget"
