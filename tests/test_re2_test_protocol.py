"""Offline checks for the RE2 test freeze. No real recordings are needed."""

from pathlib import Path

import pandas as pd
import pytest

from rootiq.evaluation.re2_test import predict_metrics
from rootiq.evaluation.splits import canonical_json

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def runner(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    import freeze_re2_test

    return freeze_re2_test


def test_public_protocol_tracks_code_and_has_no_assignments(runner):
    contract = runner.protocol(ROOT)
    text = (ROOT / runner.PROTOCOL_PATH).read_bytes()
    assert text == canonical_json(contract).encode()
    assert contract["methods"] == [contract["primary"]] == [contract["baseline"]] == ["metrics"]
    assert contract["windows"]["seconds_each_side"] == 180
    assert contract["evaluation"]["primary_metric"] == "top_1"
    for forbidden in (b"data/private", b"source_case", b"re2ob_", b"inc_", b"RE2-OB|"):
        assert forbidden not in text


def assignments():
    return [
        {
            "source_case": f"re2ob_shop{i // 3}_cpu_{i % 3 + 1}",
            "partition": "test",
            "scenario_group": f"group{i // 3}",
            "root_cause_service": "shop",
            "fault": "cpu",
            "repetition": i % 3 + 1,
        }
        for i in range(18)
    ]


@pytest.fixture
def sandbox(runner, tmp_path, monkeypatch):
    # Use real digest, protocol and publication logic with synthetic upstream records.
    for path in (runner.VALIDATION_PROTOCOL, *runner.PROTECTED_FILES):
        dest = tmp_path / path
        dest.parent.mkdir(exist_ok=True, parents=True)
        dest.write_bytes((ROOT / path).read_bytes())
    for path in (runner.SPLIT_PATH, *runner.VALIDATION_RECORDS):
        dest = tmp_path / path
        dest.parent.mkdir(exist_ok=True, parents=True)
        dest.write_bytes(b"{}")
    public = tmp_path / runner.VALIDATION_PROTOCOL
    validation = runner.read_json(public)
    validation["split_sha256"] = runner.digest(tmp_path / runner.SPLIT_PATH)
    public.write_bytes(canonical_json(validation).encode())
    contract = runner.protocol(tmp_path)
    (tmp_path / runner.PROTOCOL_PATH).write_bytes(canonical_json(contract).encode())
    split = {"dataset_revision": contract["dataset_revision"], "assignments": assignments()}
    monkeypatch.setattr(runner, "project_split", lambda root: split)
    monkeypatch.setattr(
        runner,
        "replay_validation",
        lambda root: ({"decision": {"selected": "metrics"}}, {"rankings": None}),
    )
    monkeypatch.setattr(runner, "check_metric_replay", lambda *args: None)
    return tmp_path


def test_freeze_is_create_once_and_verification_never_opens_test_data(runner, sandbox):
    path = sandbox / runner.PLAN_PATH
    with pytest.raises(FileNotFoundError, match="Missing RE2 test plan"):
        runner.test_plan(sandbox)
    assert not path.exists()
    plan = runner.test_plan(sandbox, freeze=True)
    assert plan["assignments"] == assignments()
    assert len(plan["validation_sha256"]) == 4
    stamp = path.stat().st_mtime_ns
    # Later verification must work even after acquisition, without reading any telemetry.
    raw = sandbox / "data/private/raw" / assignments()[0]["source_case"]
    raw.mkdir(parents=True)
    (raw / "metrics.parquet").write_bytes(b"not a parquet file")
    assert runner.test_plan(sandbox) == runner.test_plan(sandbox, freeze=True) == plan
    assert path.stat().st_mtime_ns == stamp
    path.write_bytes(b"{}")
    with pytest.raises(ValueError, match="re2_test_plan"):
        runner.test_plan(sandbox, freeze=True)
    assert path.read_bytes() == b"{}"


@pytest.mark.parametrize(
    "marker",
    [
        "raw/re2ob_shop0_cpu_1",
        "re2_test_ids.json",
        "re2_test_set.json",
        "splits/re2_test_predictions_v1.json",
        "splits/re2_test_results_v1.json",
    ],
)
def test_prior_acquisition_blocks_first_freeze(runner, sandbox, marker):
    path = sandbox / "data/private" / marker
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()
    with pytest.raises(ValueError, match="precede"):
        runner.test_plan(sandbox, freeze=True)
    assert not (sandbox / runner.PLAN_PATH).exists()


@pytest.mark.parametrize("mutation", ["method", "missing", "race", "code", "split"])
def test_invalid_provenance_stops_publication(runner, sandbox, monkeypatch, mutation):
    if mutation == "method":
        monkeypatch.setattr(
            runner,
            "replay_validation",
            lambda root: ({"decision": {"selected": "graph_no_logs"}}, {}),
        )
    elif mutation == "missing":
        (sandbox / runner.PREDICTIONS_PATH).unlink()
    elif mutation == "race":
        monkeypatch.setattr(
            runner,
            "check_metric_replay",
            lambda *args: (sandbox / "data/private/re2_test_ids.json").touch(),
        )
    elif mutation == "code":
        (sandbox / runner.PROTECTED_FILES[0]).write_bytes(b"changed")
    else:
        (sandbox / runner.SPLIT_PATH).write_bytes(b"changed")
    with pytest.raises((FileNotFoundError, ValueError)):
        runner.test_plan(sandbox, freeze=True)
    assert not (sandbox / runner.PLAN_PATH).exists()


def test_bound_records_cannot_be_swapped_after_freezing(runner, sandbox):
    runner.test_plan(sandbox, freeze=True)
    (sandbox / runner.SELECTION_PATH).write_bytes(b'{"changed":true}')
    with pytest.raises(ValueError, match="re2_test_plan"):
        runner.test_plan(sandbox)


def test_metric_windows_include_onset_exclude_future_and_keep_missing_services():
    t = pd.date_range("2026-01-01", periods=361, freq="s", tz="UTC")
    metrics = pd.DataFrame({"shop_cpu": 1.0, "cache_mem": float("nan")}, index=t)
    metrics.loc[t[180] :, "shop_cpu"] = 9.0
    metrics.loc[t[-1], "shop_cpu"] = 999.0
    tables = predict_metrics(metrics, t[180])
    detail = tables["metric_evidence"].iloc[0]
    assert detail.before_samples == detail.after_samples == 180
    assert detail.before_median == 1 and detail.after_median == 9
    scores = tables["rankings"].set_index("service")
    assert scores.at["shop", "rank"] == 1 and pd.isna(scores.at["cache", "rank"])
    assert scores.at["cache", "available_signals"] == 0
    with pytest.raises(ValueError, match="cover"):
        predict_metrics(metrics.iloc[1:], t[180])


def test_replay_rejects_score_drift_even_if_the_rank_is_unchanged(runner, tmp_path, monkeypatch):
    t = pd.date_range("2026-01-01", periods=361, freq="s", tz="UTC")
    metrics = pd.DataFrame({"shop_cpu": [1.0] * 180 + [9.0] * 181}, index=t)
    monkeypatch.setattr(runner, "load_metrics", lambda path: metrics)
    monkeypatch.setattr(runner, "digest", lambda path: "unchanged")
    registry = {"cases": [], "file_sha256": {}}
    normal = predict_metrics(metrics, t[180])["rankings"]
    extra = normal.assign(service="trace_only", score=float("nan"), available_signals=0)
    extra["rank"] = pd.Series([pd.NA], dtype="Int64")
    frames = []
    for i in range(18):
        identifier = f"inc_{i:032x}"
        registry["cases"].append(
            {"incident_id": identifier, "inject_time": int(t[180].timestamp())}
        )
        registry["file_sha256"][f"data/blind/{identifier}/metrics.parquet"] = "unchanged"
        frames.append(pd.concat([normal, extra]).assign(incident_id=identifier))
    expected = pd.concat(frames, ignore_index=True)
    runner.check_metric_replay(tmp_path, registry, expected)
    expected.loc[0, "score"] -= 0.1
    with pytest.raises(ValueError, match="reproduce"):
        runner.check_metric_replay(tmp_path, registry, expected)


@pytest.fixture
def batch():
    plan = {"purpose": "re2_final_test_only", "primary": "metrics", "assignments": assignments()}
    cases, inventory, rows = [], {}, []
    for i, assignment in enumerate(plan["assignments"]):
        identifier = f"inc_{i:032x}"
        cases.append({**assignment, "incident_id": identifier})
        inventory[identifier] = {"shop", "db"}
        # First case ties, second abstains, third has an unsupported root.
        for service in ("shop", "db"):
            supported = i != 1 and (i == 0 or (service == "shop") != (i == 2))
            rows.append(
                dict(
                    incident_id=identifier,
                    service=service,
                    method="metrics",
                    score=0.5 if supported else 0.0,
                    available_signals=1,
                    rank=(2 if i == 0 else 1) if supported else None,
                )
            )
    return plan, cases, pd.DataFrame(rows), inventory


def test_frozen_evaluation_includes_all_incidents_and_scenarios(runner, batch):
    tables = runner.evaluate_test(*batch)
    overall = tables["overall"].iloc[0]
    assert overall.incidents == 18 and overall.top_1 == 15
    assert overall.top_3 == overall.top_5 == 16
    assert overall.top_ties == overall.abstained == 1
    assert overall.mrr == pytest.approx(15.5 / 18)
    assert tables["scenario_results"].incidents.tolist() == [3] * 6


@pytest.mark.parametrize(
    "change", ["label", "method", "duplicate", "missing", "rank", "score", "signal", "partition"]
)
def test_blind_batch_requires_complete_consistent_rows(runner, batch, change):
    plan, cases, rows, inventory = batch
    if change == "label":
        rows["fault"] = "cpu"
    elif change == "method":
        rows.loc[0, "method"] = "graph_no_logs"
    elif change == "duplicate":
        rows = pd.concat([rows, rows.iloc[:1]])
    elif change == "missing":
        rows = rows.iloc[1:]
    elif change == "rank":
        rows.loc[0, "rank"] = 1
    elif change == "score":
        rows.loc[0, "score"] = float("inf")
    elif change == "signal":
        rows.loc[0, "available_signals"] = 0
    else:
        cases[0]["partition"] = "validation"
    with pytest.raises(ValueError):
        runner.evaluate_test(plan, cases, rows, inventory)
