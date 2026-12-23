"""Check holdout membership and completeness of paired test predictions."""

from pathlib import Path

import pytest


@pytest.fixture
def runner(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import run_test_evaluation

    return run_test_evaluation


def test_final_metrics_count_unsupported_roots_as_misses(runner):
    plan = {"primary": "selected", "comparison": "default"}
    cases = {"i": {"root_cause_service": "cart", "fault": "cpu", "scenario_group": "g"}}
    predictions = [
        {
            "candidate": candidate,
            "incident_id": "i",
            "reference_bins": 47,
            "normal_bins": 11,
            "post_bins": 59,
            "normal_alert_bins": 0,
            "ranking": [{"service": "cart", "score": 0.0, "coverage": 1.0}],
        }
        for candidate in ("selected", "default")
    ]
    result = runner.summarize(runner.evaluate_predictions(predictions, cases, plan), "candidate")
    assert result.root_top5.tolist() == [0, 0]
    assert result.mrr.tolist() == [0, 0]
    assert result.abstentions.tolist() == [1, 1]
    with pytest.raises(ValueError, match="one prediction"):
        runner.evaluate_predictions(predictions[:1], cases, plan)
    predictions[0]["post_bins"] = 58
    with pytest.raises(ValueError, match="identical windows"):
        runner.evaluate_predictions(predictions, cases, plan)


def test_test_partition_cannot_select_training_rows(runner):
    from prepare_validation_set import holdout_assignments

    assignments = [
        {"partition": "test", "source_case": f"re1ob_service{service}_cpu_{repetition}"}
        for service in range(5)
        for repetition in range(1, 6)
    ]
    split = {"assignments": [*assignments, {"partition": "train", "source_case": "ignored"}]}
    assert holdout_assignments(split, "test") == assignments
    split["assignments"][0] = {"partition": "validation", "source_case": "ignored"}
    with pytest.raises(ValueError, match="25 unique test"):
        holdout_assignments(split, "test")


def test_replay_checks_prediction_contents_without_replacing_files(runner, monkeypatch, tmp_path):
    import verify_evaluations as audit

    from rootiq.evaluation.splits import canonical_json

    def save(relative, value):
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(canonical_json(value).encode())
        return path

    plan = {
        "primary": "selected",
        "comparison": "default",
        "selected_protocol": {"score": 0.6},
        "default_protocol": {"score": 0.2},
    }
    relative = "data/blind/i/metrics.parquet"
    metrics = save(relative, {})
    registry = {
        "cases": [{"incident_id": "i", "inject_time": 5}],
        "file_sha256": {relative: audit.digest(metrics)},
    }
    monkeypatch.setattr(audit, "load_metrics", lambda path: None)
    monkeypatch.setattr(audit, "predict_statistical", lambda frame, onset, protocol: protocol)
    batch = {
        "provenance": {
            "plan_sha256": audit.digest(save(audit.PLAN_PATH, plan)),
            "registry_sha256": audit.digest(save(audit.REGISTRY_PATH, registry)),
        },
        "predictions": [
            {"incident_id": "i", "candidate": "selected", "score": 0.6},
            {"incident_id": "i", "candidate": "default", "score": 0.2},
        ],
    }
    with pytest.raises(FileNotFoundError):
        audit.replay_re1(tmp_path, plan, registry)
    assert not (tmp_path / audit.PREDICTIONS_PATH).exists()
    save(audit.PREDICTIONS_PATH, batch)
    assert audit.replay_re1(tmp_path, plan, registry) == batch["predictions"]
    batch["predictions"][1]["score"] = 0.9
    path = save(audit.PREDICTIONS_PATH, batch)
    with pytest.raises(ValueError, match="predictions"):
        audit.replay_re1(tmp_path, plan, registry)
    assert path.read_bytes() == canonical_json(batch).encode()
    metrics.write_bytes(b"changed")
    with pytest.raises(ValueError, match="metrics changed"):
        audit.replay_re1(tmp_path, plan, registry)


def test_report_audit_checks_membership_and_content_without_repair(runner, tmp_path):
    import verify_evaluations as audit

    def render(output, content):
        (output / "index.html").write_bytes(content)

    relative = Path("reports/generated/test")
    output = tmp_path / relative
    args = tmp_path, relative, render, b"correct\n"
    with pytest.raises(FileNotFoundError):
        audit.check_exports(*args)
    assert not output.exists()
    output.mkdir(parents=True)
    with pytest.raises(ValueError, match="index.html"):
        audit.check_exports(*args)
    render(output, b"correct\r\n")
    audit.check_exports(*args)
    render(output, b"stale\n")
    with pytest.raises(ValueError, match="index.html"):
        audit.check_exports(*args)
    assert (output / "index.html").read_bytes() == b"stale\n"
    (output / "old.json").write_bytes(b"{}")
    with pytest.raises(ValueError, match="old.json"):
        audit.check_exports(*args)
    assert not list((tmp_path / ".cache").iterdir())


@pytest.mark.parametrize(
    ("name", "original", "reordered", "changed"),
    [
        ("incident_results.csv", "id,rank\na,1\nb,2", "rank,id\n1,a\n2,b", "rank,id\n2,a\n1,b"),
        (
            "predictions.jsonl",
            '{"id":"a","rank":1}\n{"id":"b","rank":2}',
            '{"rank":1,"id":"a"}\n{"rank":2,"id":"b"}',
            '{"rank":2,"id":"b"}\n{"rank":1,"id":"a"}',
        ),
    ],
)
def test_report_audit_preserves_values_and_row_order(
    runner, tmp_path, name, original, reordered, changed
):
    import verify_evaluations as audit

    path = tmp_path / name
    path.write_text(original, encoding="utf-8")
    expected = audit.export_content(path)
    path.write_text(reordered, encoding="utf-8")
    assert audit.export_content(path) == expected
    path.write_text(changed, encoding="utf-8")
    assert audit.export_content(path) != expected


def test_partition_audit_distinguishes_scenario_reuse_from_file_reuse(
    runner, monkeypatch, tmp_path, capsys
):
    import verify_evaluations as audit

    registries = {}
    for prefix in ("", "re2_"):
        for partition in ("training", "validation", "test"):
            key = prefix + partition
            fault = "cpu" if key in ("training", "re2_test") else key
            registries[key + "_set.json"] = {
                "cases": [{"incident_id": key, "root_cause_service": "shop", "fault": fault}],
                "file_sha256": {f"data/blind/{key}/metrics.parquet": key},
            }
    monkeypatch.setattr(audit, "read_json", lambda path: registries[path.name])
    audit.audit_partitions(tmp_path)
    assert "RE2 test combinations also in RE1 training: 1/1" in capsys.readouterr().out
    registries["test_set.json"]["cases"][0]["fault"] = "cpu"
    with pytest.raises(ValueError, match="RE1 scenario"):
        audit.audit_partitions(tmp_path)
    registries["test_set.json"]["cases"][0]["fault"] = "test"
    registries["re2_test_set.json"]["file_sha256"]["data/blind/re2_test/metrics.parquet"] = "test"
    with pytest.raises(ValueError, match="Repeated"):
        audit.audit_partitions(tmp_path)
