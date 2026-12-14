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
