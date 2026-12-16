"""Use synthetic blind rankings to exercise the RE2 protocol without holdout data."""

import json
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def runner(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    import freeze_re2_validation

    return freeze_re2_validation


def test_reviewed_protocol_pins_current_code_and_excludes_private_data(runner):
    public = json.loads((ROOT / runner.PROTOCOL_PATH).read_text(encoding="utf-8"))
    assert public["selection"] == runner.selection_rule(runner.METHODS)
    assert public["methods"] == list(runner.METHODS)
    assert public["scoring"] == runner.asdict(runner.TemporalConfig())
    assert public["inputs_sha256"] == {
        path: runner.digest(ROOT / path) for path in runner.PROTECTED_FILES
    }
    for private in ("data/private", "source_case", "re2ob_", "inc_", "RE2-OB|"):
        assert private not in json.dumps(public)


def batch(runner, *, baseline=None, graph=None):
    # Other methods always get perfect scores and must never win selection.
    assignments, cases, rows = [], [], []
    for i in range(18):
        assignment = {
            "source_case": f"recording_{i}",
            "scenario_group": f"scenario_{i // 3}",
            "repetition": i % 3 + 1,
            "partition": "validation",
            "fault": f"failure_{i // 3}",
            "root_cause_service": "db",
        }
        assignments.append(assignment)
        incident = f"inc_{i:032x}"
        cases.append({**assignment, "incident_id": incident})
        for method in runner.METHODS:
            root_rank = {"metrics": baseline, "graph_no_logs": graph}.get(method)
            pos = (root_rank or {}).get(i, 2) if method in ("metrics", "graph_no_logs") else 1
            services = ["a", "b", "c"]
            services.insert(pos - 1 if pos else 3, "db")
            for rank, service in enumerate(services, 1):
                # None abstains, zero leaves the injected service unranked.
                supported = pos is not None and (pos != 0 or service != "db")
                rows.append(
                    {
                        "incident_id": incident,
                        "method": method,
                        "service": service,
                        "score": (5 - rank) / 5 if supported else 0.0,
                        "rank": rank if supported else None,
                        "available_signals": 1,
                    }
                )
    return {"assignments": assignments}, cases, pd.DataFrame(rows)


@pytest.mark.parametrize(
    ("baseline", "graph", "failed"),
    [
        ({}, {0: 1}, None),
        ({}, {}, "more_top_1_hits"),
        ({}, {0: 1, 1: 4}, "no_fewer_top_3_hits"),
        ({}, {0: 1, 1: 3, 2: 3, 3: 3, 4: 3}, "no_lower_mrr"),
        ({1: 0}, {0: 1, 1: None}, "no_more_abstentions"),
        # Three moves from rank two to three exactly cancel one gain from two to one.
        ({}, {0: 1, 1: 3, 2: 3, 3: 3}, None),
    ],
)
def test_only_predeclared_challenger_can_replace_metrics(runner, baseline, graph, failed):
    plan, cases, rankings = batch(runner, baseline=baseline, graph=graph)
    results, decision = runner.evaluate_validation(
        plan, cases, rankings.sample(frac=1, random_state=12)
    )
    assert len(results) == 144
    assert decision["selected"] == ("metrics" if failed else "graph_no_logs")
    assert [k for k, passed in decision["checks"].items() if not passed] == (
        [failed] if failed else []
    )


def test_last_position_in_ties_and_unranked_roots(runner):
    plan, cases, rankings = batch(runner, baseline={1: 0, 2: None})
    tie = rankings.incident_id.eq(cases[0]["incident_id"]) & rankings.method.eq("metrics")
    rankings.loc[tie & rankings.service.eq("a"), ["score", "rank"]] = [0.6, 2]
    results, _ = runner.evaluate_validation(plan, cases, rankings)
    metrics = results[results.method.eq("metrics")].reset_index(drop=True)
    assert metrics.at[0, "top_tie"] and metrics.at[0, "rr"] == 0.5
    assert not metrics.at[1, "abstained"] and metrics.at[2, "abstained"]
    assert metrics.loc[1:2, "rr"].eq(0).all()


@pytest.mark.parametrize("mutation", ["duplicate", "missing", "unknown", "score", "rank", "case"])
def test_invalid_batch_cannot_select_a_method(runner, mutation):
    plan, cases, rankings = batch(runner)
    if mutation == "duplicate":
        rankings = pd.concat([rankings, rankings.iloc[:1]])
    elif mutation == "missing":
        rankings = rankings.iloc[1:]
    elif mutation == "unknown":
        rankings.loc[0, "method"] = "extra"
    elif mutation == "score":
        rankings.loc[0, "score"] = float("inf")
    elif mutation == "rank":
        rankings.loc[0, "rank"] = 4
    else:
        cases[0]["partition"] = "test"
    with pytest.raises(ValueError):
        runner.evaluate_validation(plan, cases, rankings)
