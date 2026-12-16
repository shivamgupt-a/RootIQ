"""Exercise the final RE2 workflow on synthetic metrics, without real test files."""

from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def cohort(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    import prepare_re2_test_set as prep
    import run_re2_test as runner

    (tmp_path / prep.PLAN_PATH).parent.mkdir(parents=True)
    (tmp_path / runner.PROTOCOL_PATH).parent.mkdir(parents=True)
    (tmp_path / runner.PROTOCOL_PATH).write_bytes(b"{}")
    for path in (prep.TRAINING, prep.VALIDATION):
        prep.publish_json(tmp_path / path, {"file_sha256": {}, "cases": []})
    names, records = [], []
    for i in range(18):
        service = f"shop{i // 3}"
        name = f"re2ob_{service}_cpu_{i % 3 + 1}"
        start = (i + 1) * 1000
        names.append(
            dict(
                source_case=name,
                partition="test",
                root_cause_service=service,
                fault="cpu",
                scenario_group=f"group{i // 3}",
                repetition=i % 3 + 1,
            )
        )
        records.append(
            dict(
                case=name,
                time_start=start,
                time_end=start + 360,
                inject_time=start + 180,
                normal_timesteps=180,
                n_timesteps=361,
                n_metrics=2,
            )
        )
        raw = tmp_path / "data/private/raw" / name
        raw.mkdir(parents=True)
        # One first-place miss and one abstention.
        pd.DataFrame(
            {
                "time": range(start, start + 361),
                f"{service}_cpu": [1.0] * 180 + [1.0 if i == 1 else 5.0] * 181,
                "db_mem": [1.0] * 180 + [10.0 if i == 0 else 1.0] * 181,
            }
        ).to_parquet(raw / "metrics.parquet", index=False)
    pd.DataFrame(records).to_parquet(tmp_path / prep.INDEX_PATH, index=False)
    plan = dict(
        purpose="re2_final_test_only",
        primary="metrics",
        assignments=names,
        dataset_revision="a" * 40,
        protocol_sha256=prep.digest(tmp_path / runner.PROTOCOL_PATH),
        split_sha256="b" * 64,
    )
    prep.publish_json(tmp_path / prep.PLAN_PATH, plan)
    monkeypatch.setattr(prep, "test_plan", lambda root: plan)
    return prep, runner, plan


def test_final_run_reads_blind_batch_before_label_join(tmp_path, cohort, monkeypatch):
    prep, runner, plan = cohort
    assert prep.download_plan(tmp_path)["source_cases"] == [
        r["source_case"] for r in plan["assignments"]
    ]
    _, registry = prep.prepare(tmp_path)
    assert len(registry["file_sha256"]) == 54
    predictions = tmp_path / runner.PREDICTIONS_PATH
    results = tmp_path / runner.RESULTS_PATH
    evaluate = runner.evaluate_test

    def after_save(plan, cases, rankings, inventory):
        batch = prep.read_json(predictions)
        assert len(batch["rankings"]) == 36
        assert all(
            set(row) == {"incident_id", "method", "service", "rank", "score", "available_signals"}
            for row in batch["rankings"]
        )
        assert all(
            word not in predictions.read_text(encoding="utf-8")
            for word in ("root_cause_service", "source_case", "scenario_group", "fault", "re2ob_")
        )
        return evaluate(plan, cases, rankings, inventory)

    monkeypatch.setattr(runner, "evaluate_test", after_save)
    with pytest.raises(FileNotFoundError, match="predictions"):
        runner.run(tmp_path, verify_only=True)
    assert not predictions.exists()
    summary, tables = runner.run(tmp_path)
    assert summary["overall"]["top_1"] == 16
    assert summary["overall"]["top_3"] == 17
    assert summary["overall"]["abstained"] == 1
    assert len(summary["scenario_results"]) == 6
    assert summary["predictions_sha256"] == prep.digest(predictions)
    assert prep.read_json(results) == summary
    misses = runner.miss_evidence(tables)
    assert misses.role.tolist() == ["Injected", "Leader", "Injected"]
    assert misses.service.tolist() == ["shop0", "db", "shop0"]
    gaps = runner.closest_rankings(tables)
    assert len(gaps) == 1
    assert gaps.iloc[0].first_metric == "db_mem"
    assert gaps.iloc[0].second_metric == "shop0_cpu"
    assert gaps.iloc[0].gap > 0
    output = tmp_path / runner.REPORT_PATH
    runner.report(output, summary, tables)
    assert (output / "summary.json").read_bytes() == results.read_bytes()
    assert "16 of 18" in (output / "index.html").read_text(encoding="utf-8")
    assert all((output / f"{k}.csv").is_file() for k in [*tables, "miss_evidence", "score_gaps"])
    stamps = [p.stat().st_mtime_ns for p in (predictions, results)]
    assert runner.run(tmp_path, verify_only=True)[0] == summary
    assert stamps == [p.stat().st_mtime_ns for p in (predictions, results)]

    monkeypatch.setattr(runner, "evaluate_test", lambda *args: pytest.fail("unexpected join"))
    predictions.write_bytes(b"{}")
    with pytest.raises(ValueError, match="predictions"):
        runner.run(tmp_path)
    assert predictions.read_bytes() == b"{}"
    predictions.unlink()
    with pytest.raises(FileNotFoundError, match="predictions"):
        runner.run(tmp_path)


@pytest.mark.parametrize("change", ["partition", "path", "method", "duplicate"])
def test_unexpected_assignments_rejected_before_download(cohort, tmp_path, change):
    prep, _, plan = cohort
    first = plan["assignments"][0]
    if change == "partition":
        first["partition"] = "validation"
    elif change == "path":
        first["source_case"] = "../re2ob_shop0_cpu_1"
    elif change == "method":
        plan["primary"] = "graph"
    else:
        first["source_case"] = plan["assignments"][1]["source_case"]
    with pytest.raises(ValueError, match="assignments"):
        prep.download_plan(tmp_path)


def test_copied_training_metrics_block_export(tmp_path, cohort):
    prep, _, plan = cohort
    name = plan["assignments"][0]["source_case"]
    raw = tmp_path / "data/private/raw" / name / "metrics.parquet"
    registry = tmp_path / prep.TRAINING
    registry.write_text(
        '{"cases": [], "file_sha256": {"training": "' + prep.digest(raw) + '"}}', encoding="utf-8"
    )
    with pytest.raises(ValueError, match="Duplicate"):
        prep.prepare(tmp_path)
    assert not (tmp_path / prep.IDS_PATH).exists()


def test_blind_data_tamper_fails_without_writing_predictions(tmp_path, cohort):
    prep, runner, _ = cohort
    _, registry = prep.prepare(tmp_path)
    identifier = registry["cases"][0]["incident_id"]
    path = tmp_path / "data/blind" / identifier / "metrics.parquet"
    frame = pd.read_parquet(path)
    frame.loc[0, "db_mem"] = 999
    frame.to_parquet(path, index=False)
    with pytest.raises(ValueError, match="differ"):
        runner.run(tmp_path)
    assert not (tmp_path / runner.PREDICTIONS_PATH).exists()


def test_changed_results_and_lost_registry_are_never_replaced(tmp_path, cohort):
    prep, runner, _ = cohort
    prep.prepare(tmp_path)
    runner.run(tmp_path)
    results = tmp_path / runner.RESULTS_PATH
    results.write_bytes(b"{}")
    with pytest.raises(ValueError, match="re2_test_results"):
        runner.run(tmp_path)
    assert results.read_bytes() == b"{}"
    (tmp_path / prep.REGISTRY_PATH).unlink()
    with pytest.raises(ValueError, match="recreate"):
        prep.prepare(tmp_path)
