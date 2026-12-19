"""Published ranking formulas, shared clocks and persistence checks without private data."""

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from sklearn.preprocessing import RobustScaler, StandardScaler

from rootiq.evaluation.published import METHODS, metric_peaks, rank_window, summarize

ID = "inc_" + "e" * 32
TIMES = pd.date_range("2026-01-01", periods=721, freq="s", tz="UTC")


@pytest.fixture
def runner(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import run_published_benchmark

    return run_published_benchmark


def test_protocol_matches_source_files(runner):
    assert runner.protocol(runner.ROOT) == runner.read_json(runner.ROOT / runner.PUBLIC)


@pytest.mark.parametrize("filtered", [False, True])
def test_peak_scores_match_per_column_reference_scalers(filtered):
    before = pd.DataFrame(
        {
            "a_cpu": np.arange(180.0),
            "b_mem": np.arange(180.0) ** 3,
            "c_mem": np.tile([0.0, 0.0, 0.0, 0.0, 1.0], 36),
        }
    )
    after = before.copy()
    after.loc[0, "a_cpu"] = -1e8
    after.loc[1, "a_cpu"] = 500.0
    after.loc[2, "b_mem"] = np.nan
    scores = metric_peaks(before, after, filtered=filtered)
    for name, model in (("BARO", RobustScaler), ("N-Sigma", StandardScaler)):
        for metric in before:
            units = 1e6 if filtered and metric.endswith("_mem") else 1
            ref = before[[metric]].dropna().to_numpy() / units
            post = after[[metric]].dropna().to_numpy() / units
            expected = model().fit(ref).transform(post).max()
            assert scores.at[metric, name] == pytest.approx(expected)
    assert scores.at["a_cpu", "N-Sigma"] < 10  # Large negative outlier cannot win.


def test_constant_step_missing_data_ties_and_exclusive_boundary():
    data = pd.DataFrame(
        {"a_cpu": [1] * 360 + [9] * 361, "b_cpu": [1] * 360 + [9] * 361, "c_mem": [np.nan] * 721},
        index=TIMES,
    )
    data.loc[TIMES[540], "b_cpu"] = 999
    ranks = rank_window(data, TIMES[360])
    assert set(ranks) == set(METHODS)
    for name in ("RootIQ", "N-Sigma", "BARO"):
        assert ranks[name] == {"a": 2, "b": 2, "c": None}
    for name in ("N-Sigma (filtered)", "BARO (filtered)"):
        assert all(v is None for v in ranks[name].values())
    with pytest.raises(ValueError, match="Incomplete"):
        rank_window(data.iloc[:540], TIMES[360])


def test_coverage_gate_applies_to_both_windows():
    x = pd.DataFrame({"shop_cpu": np.arange(180.0)})
    y = x + 200
    x.iloc[:60] = np.nan
    y.iloc[:60] = np.nan
    assert len(metric_peaks(x, y)) == 1
    assert metric_peaks(x.iloc[61:], y).empty
    assert metric_peaks(x, y.iloc[61:]).empty


def test_paired_counts_and_mrr_include_misses():
    rows = [
        {"rank": rank, "rootiq_rank": root, "status": state}
        for rank, root, state in [
            (1, 2, "ranked"),
            (2, 1, "tied"),
            (None, None, "abstained"),
            (None, None, "no_diagnosis"),
        ]
    ]
    stats = summarize(rows)
    assert stats["n"] == 4 and stats["mrr"] == 0.375
    assert stats["top_1"] == stats["tied"] == stats["no_diagnosis"] == stats["abstained"] == 1
    assert stats["rootiq_only"] == stats["method_only"] == 1


@pytest.mark.parametrize("shift", [True, False])
def test_persist_before_schedule_and_labels_and_refuse_overwrites(
    runner, tmp_path, monkeypatch, shift
):
    private = tmp_path / runner.PRIVATE
    private.mkdir(parents=True)
    (private / "plan.json").write_bytes(b"{}")
    previous = tmp_path / runner.phase23.PRIVATE
    previous.mkdir(parents=True)
    (previous / "inputs.json").write_bytes(b"{}")
    data = pd.DataFrame(
        {"time": TIMES.as_unit("s").asi8, "a_cpu": [1] * 360 + [5 if shift else 1] * 361}
    )
    path = tmp_path / "input.parquet"
    data.to_parquet(path, index=False)
    prior = {}
    inputs = {}
    names = {}
    cases = []
    for i in range(30):
        key = f"inc_{i:032x}"
        frame = runner.load_metrics(path)
        prior[key] = (
            runner.phase23.blind_pair(key, frame)
            if not prior
            else {**next(iter(prior.values())), "incident_id": key}
        )
        inputs[key] = (path, runner.digest(path))
        names[i] = key
        cases.append(
            dict(
                dataset="RE3-OB",
                inject_time=int(TIMES[360].timestamp()),
                root_cause_service="a",
                fault="f1",
                repetition=i,
            )
        )
    (previous / "events.json").write_text(
        json.dumps(
            {"inputs_sha256": runner.digest(previous / "inputs.json"), "runs": list(prior.values())}
        )
    )
    monkeypatch.setattr(
        runner,
        "plan",
        lambda root: (pd.DataFrame(cases), names, set(), {k: v for k, (_, v) in inputs.items()}),
    )
    monkeypatch.setattr(runner.phase23, "prepare", lambda *args: inputs)
    known = runner.score_known

    def checked(*args):
        blind = (private / "automatic.json").read_text(encoding="utf-8")
        assert "inject_time" not in blind and "root_cause_service" not in blind
        assert len(json.loads(blind)["predictions"]) == 30
        return known(*args)

    monkeypatch.setattr(runner, "score_known", checked)
    results = runner.run(tmp_path)
    assert len(results["incidents"]) == 300
    for row in results["overall"]:
        if row["mode"] == "Automatic":
            assert row["no_diagnosis"] == (0 if shift else 30)
        if row["method"] == "RootIQ":
            assert row["top_1"] == (30 if shift else 0)
    assert runner.run(tmp_path, verify_only=True) == results
    target = private / "automatic.json"
    target.write_bytes(b"changed")
    with pytest.raises(ValueError, match="automatic.json"):
        runner.run(tmp_path)
    assert target.read_bytes() == b"changed"
