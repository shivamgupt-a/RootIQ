"""Check direction, timing and evidence bounds on a small call graph."""

import json
from pathlib import Path

import pandas as pd
import pytest

from rootiq.detection import StatisticalDetector
from rootiq.ranking import rank_services
from rootiq.ranking.dependencies import DependencyGraph, rank_with_dependencies


def checked_graph(*callers):
    return DependencyGraph.from_config(
        {
            "schema_version": 1,
            "source_type": "reference_deployment",
            "source_url": "https://example.com/manifest",
            "max_lag_seconds": 60,
            "support_weight": 0.25,
            "edges": [
                {"caller": caller, "callee": "catalogue", "setting": "ADDRESS", "line": 1}
                for caller in callers
            ],
        }
    )


def evidence(callee_start, caller_start, *, caller_metric="checkout_latency"):
    times = pd.date_range("2025-01-01", periods=500, freq="s", tz="UTC")
    pre = pd.DataFrame(
        0.0, index=times[:300], columns=["catalogue_cpu", caller_metric, "web_error"]
    )
    post = pd.DataFrame(0.0, index=times[300:], columns=pre.columns)
    if callee_start is not None:
        post.loc[times[300 + callee_start] :, "catalogue_cpu"] = 1.0
    post.loc[times[300 + caller_start] :, [caller_metric, "web_error"]] = 1.0
    return StatisticalDetector().fit(pre).score(post)


def test_graph_keeps_only_largest_bounded_support_and_includes_unlisted_services():
    result = evidence(0, 20)
    original = rank_services(result).set_index("service")
    ranked, edges = rank_with_dependencies(result, checked_graph("checkout", "web", "missing"))
    ranked = ranked.set_index("service")
    assert set(ranked.index) == set(original.index)
    supports = edges.loc[edges.status.eq("supports_callee")]
    assert supports.lag_seconds.tolist() == [20, 20]
    assert supports.caller_symptom.tolist() == ["checkout_latency", "web_error"]
    assert ranked.at["catalogue", "dependency_support"] == supports.support.max()
    assert ranked.at["catalogue", "dependency_support"] <= original.at["catalogue", "score"] / 4
    assert ranked.at["catalogue", "supporting_caller"] == "checkout"
    assert ranked.at["checkout", "score"] == original.at["checkout", "score"]
    assert edges.loc[edges.caller.eq("missing"), "status"].item() == "endpoint_not_in_telemetry"


@pytest.mark.parametrize(
    "callee, caller, caller_metric, status",
    [
        (0, 0, "checkout_latency", "same_bin"),
        (20, 0, "checkout_latency", "caller_confirmed_first"),
        (0, 65, "checkout_latency", "lag_exceeds_limit"),
        (None, 20, "checkout_latency", "no_callee_confirmation"),
        (0, 20, "checkout_cpu", "no_caller_latency_or_error_confirmation"),
    ],
)
def test_absent_late_or_wrong_kind_of_evidence_cannot_raise_a_rank(
    callee, caller, caller_metric, status
):
    result = evidence(callee, caller, caller_metric=caller_metric)
    ranks, edges = rank_with_dependencies(result, checked_graph("checkout"))
    assert edges.status.item() == status
    assert ranks.dependency_support.eq(0).all()
    assert ranks.service.tolist() == rank_services(result).service.tolist()


def test_duplicate_dependency_is_rejected():
    with pytest.raises(ValueError, match="unique"):
        checked_graph("checkout", "checkout")


def test_blind_export_keeps_nested_metric_evidence(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    from run_dependency_study import score_incident

    times = pd.date_range("2025-01-01", periods=601, freq="s", tz="UTC")
    frame = pd.DataFrame(0.0, index=times, columns=["catalogue_cpu", "checkout_latency"])
    frame.loc[times[300] :, "catalogue_cpu"] = 1.0
    frame.loc[times[320] :, "checkout_latency"] = 1.0
    protocol = {
        "reference_minutes": 4,
        "normal_check_minutes": 1,
        "post_minutes": 5,
        "detector": {},
    }
    exported, edges = score_incident(frame, times[300], protocol, checked_graph("checkout"))
    assert edges.status.item() == "supports_callee"
    decoded = json.loads(json.dumps(exported, allow_nan=False))
    assert len(decoded) == 3
    assert decoded[-1]["ranking"][0]["supporting_metrics"] == ["catalogue_cpu"]


def test_dependency_study_rejects_modified_detector_settings(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import run_dependency_study as study

    monkeypatch.setattr(study, "SCORING_FILES", ())
    point = {"id": "fixed", "threshold": 12, "persistence_bins": 6, "reference_quantile": 0.9}
    validation = {
        "split_sha256": "split",
        "selection": {"operating_points": [point]},
        "window_protocol": {"detector": {}},
        "forest": {},
    }
    plan = tmp_path / study.VALIDATION_PLAN
    plan.parent.mkdir(parents=True)
    plan.write_text(json.dumps(validation), encoding="utf-8")
    path = plan.parent / "selected_detector_v1.json"
    selected = {
        "candidate": "statistical/fixed",
        "method": "statistical",
        "split_sha256": "split",
        "validation_plan_sha256": study.digest(plan),
        "scoring_sha256": {},
        "window_protocol": study.point_settings(validation, point)[0],
    }
    path.write_text(json.dumps(selected), encoding="utf-8")
    verified, original = study.verified_selection(tmp_path, "split")
    assert verified == selected
    selected["window_protocol"]["detector"]["threshold"] = 999
    path.write_text(json.dumps(selected), encoding="utf-8")
    with pytest.raises(ValueError, match="operating point"):
        study.verified_selection(tmp_path, "split")
    (plan.parent / "test_plan_v1.json").write_text(
        json.dumps({"selection_sha256": original}), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="changed after"):
        study.verified_selection(tmp_path, "split")
