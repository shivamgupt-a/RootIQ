"""End-to-end RE2 validation checks on synthetic recordings only."""

from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def cohort(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    import prepare_re2_validation_set as prep
    import run_re2_validation as runner

    private = tmp_path / "data/private"
    (private / "splits").mkdir(parents=True)
    assignments, rows = [], []
    for i in range(18):
        service, repetition = f"app{i // 3}", i % 3 + 1
        name = f"re2ob_{service}_cpu_{repetition}"
        start = 1000 * (i + 1)
        onset = start + 180
        assignments.append(
            dict(
                source_case=name,
                partition="validation",
                scenario_group=f"g{i // 3}",
                root_cause_service=service,
                fault="cpu",
                repetition=repetition,
            )
        )
        rows.append(
            dict(
                case=name,
                time_start=start,
                time_end=start + 360,
                inject_time=onset,
                normal_timesteps=180,
                n_timesteps=361,
                n_metrics=1,
                has_logs=True,
                has_traces=True,
                n_logs=1,
                n_traces=1,
            )
        )
        raw = private / "raw" / name
        raw.mkdir(parents=True)
        pd.DataFrame(
            {
                "time": range(start, start + 361),
                "app0_cpu": [1.0] * 180 + [5.0] * 181,
            }
        ).to_parquet(raw / "metrics.parquet", index=False)
        pd.DataFrame(
            {
                "container_name": ["app0"],
                "timestamp": [onset],
                "message": ["private text"],
            }
        ).to_parquet(raw / "logs.parquet", index=False)
        pd.DataFrame(
            [
                {
                    "traceID": "private_trace",
                    "spanID": "private_span",
                    "parentSpanID": "",
                    "serviceName": "app0",
                    "startTime": onset * 1000000,
                    "startTimeMillis": onset * 1000,
                    "duration": 200,
                    "statusCode": 0,
                }
            ]
        ).to_parquet(raw / "traces.parquet", index=False)
    pd.DataFrame(rows).to_parquet(tmp_path / prep.INDEX_PATH, index=False)
    training = tmp_path / prep.TRAINING_REGISTRY
    prep.publish_json(training, {"cases": [], "file_sha256": {}})
    plan = {
        "assignments": assignments,
        "dataset_revision": "a" * 40,
        "training_registry_sha256": prep.digest(training),
        "split_sha256": "b" * 64,
        "protocol_sha256": "c" * 64,
    }
    prep.publish_json(tmp_path / prep.PLAN_PATH, plan)
    for module in (prep, runner):
        monkeypatch.setattr(module, "validation_plan", lambda root: plan)
    return prep, runner, plan


def test_saved_batch_precedes_join_and_selection_is_repeatable(tmp_path, cohort, monkeypatch):
    prep, runner, plan = cohort
    assert prep.download_plan(tmp_path)["source_cases"] == [
        row["source_case"] for row in plan["assignments"]
    ]
    _, registry = prep.prepare(tmp_path)
    assert len(registry["file_sha256"]) == 126
    predictions = tmp_path / runner.PREDICTIONS_PATH
    selection = tmp_path / runner.SELECTION_PATH
    evaluate = runner.evaluate_validation

    def check_batch(*args):
        raw = predictions.read_text(encoding="utf-8")
        for forbidden in ("source_case", "root_cause_service", "fault", "re2ob_", "private_"):
            assert forbidden not in raw
        rows = prep.read_json(predictions)["rankings"]
        assert len(rows) == 18 * 8
        assert {row["method"] for row in rows} == set(runner.METHODS)
        return evaluate(*args)

    monkeypatch.setattr(runner, "evaluate_validation", check_batch)
    summary, tables = runner.run(tmp_path)
    assert summary["decision"]["selected"] == "metrics"
    assert len(tables["incident_results"]) == 144
    assert len(tables["scenario_results"]) == 48
    assert summary["predictions_sha256"] == prep.digest(predictions)
    assert prep.read_json(selection) == summary
    output = tmp_path / runner.REPORT_PATH
    runner.report(output, summary, tables)
    assert (output / "summary.json").read_bytes() == selection.read_bytes()
    assert "VALIDATION ONLY" in (output / "index.html").read_text(encoding="utf-8")
    assert all((output / f"{key}.csv").is_file() for key in tables)
    stamps = [p.stat().st_mtime_ns for p in (predictions, selection)]
    assert runner.run(tmp_path)[0] == summary
    assert stamps == [p.stat().st_mtime_ns for p in (predictions, selection)]

    monkeypatch.setattr(runner, "evaluate_validation", lambda *args: pytest.fail("label join"))
    predictions.write_bytes(b"{}")
    with pytest.raises(ValueError, match="predictions"):
        runner.run(tmp_path)
    assert predictions.read_bytes() == b"{}"
    predictions.unlink()
    with pytest.raises(ValueError, match="Missing blind predictions"):
        runner.run(tmp_path)


def test_wrong_partition_and_training_duplicate_stop_before_export(tmp_path, cohort):
    prep, _, plan = cohort
    row = plan["assignments"][0]
    row["partition"] = "test"
    with pytest.raises(ValueError, match="18 unique"):
        prep.download_plan(tmp_path)
    row["partition"] = "validation"
    source = tmp_path / "data/private/raw" / row["source_case"] / "logs.parquet"
    training = tmp_path / prep.TRAINING_REGISTRY
    training.write_text(
        prep.canonical_json(
            {
                "cases": [],
                "file_sha256": {"training": prep.digest(source)},
            }
        ),
        encoding="utf-8",
    )
    plan["training_registry_sha256"] = prep.digest(training)
    with pytest.raises(ValueError, match="Duplicate"):
        prep.prepare(tmp_path)
    assert not (tmp_path / prep.IDS_PATH).exists()
    assert not (tmp_path / "data/blind").exists()


def test_registered_exports_cannot_be_repaired_during_scoring(tmp_path, cohort):
    prep, runner, _ = cohort
    _, registry = prep.prepare(tmp_path)
    identifier = registry["cases"][0]["incident_id"]
    logs = tmp_path / "data/blind" / identifier / "logs.parquet"
    logs.write_bytes(b"changed")
    with pytest.raises(ValueError, match="re2_validation_set"):
        runner.run(tmp_path)
    assert logs.read_bytes() == b"changed"
    assert not (tmp_path / runner.PREDICTIONS_PATH).exists()


def test_only_audited_trace_tail_is_allowed_outside_scoring(tmp_path, cohort, monkeypatch):
    prep, _, plan = cohort
    name = plan["assignments"][0]["source_case"]
    source = tmp_path / "data/private/raw" / name / "traces.parquet"
    spans = pd.read_parquet(source)
    spans["startTime"] += 200_000_000
    spans["startTimeMillis"] += 200_000
    spans.to_parquet(source, index=False)
    with pytest.raises(ValueError, match="outside the incident"):
        prep.prepare(tmp_path)
    monkeypatch.setattr(prep, "TRACE_TAIL_SHA256", prep.digest(source))
    with pytest.raises(ValueError, match="trace coverage"):
        prep.prepare(tmp_path)
    monkeypatch.setattr(prep, "TRACE_TAIL_ROWS", 1)
    row = pd.read_parquet(tmp_path / prep.INDEX_PATH).iloc[0].copy()
    row["time_end"] = row["inject_time"] + 90
    with pytest.raises(ValueError, match="overlap"):
        prep.project_trace_tail(source, row)
    _, registry = prep.prepare(tmp_path)
    assert registry["trace_starts_after_metrics"] == 1
    identifier = registry["cases"][0]["incident_id"]
    exported = tmp_path / "data/blind" / identifier / "traces.parquet"
    assert len(pd.read_parquet(exported)) == 1
