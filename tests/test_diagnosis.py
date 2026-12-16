"""Synthetic incidents for the label-free explanation and offline report layers."""

import json
from html.parser import HTMLParser
from pathlib import Path

import pandas as pd
import pytest

from rootiq.diagnosis import diagnose
from rootiq.diagnosis_report import write_reports

IDENTIFIER = "inc_" + "a" * 32
TIMES = pd.date_range("2026-01-01", periods=361, freq="s", tz="UTC")
ONSET = TIMES[180]


def series(before, after):
    return [before] * 180 + [after] * 180 + [999999.0]


def explain(**values):
    return diagnose(IDENTIFIER, pd.DataFrame(values, index=TIMES), ONSET)


def test_ranked_explanation_references_the_strongest_metric_and_second_service():
    result = explain(api_cpu=series(1.0, 5.0), api_mem=series(2.0, 2.0), db_cpu=series(1.0, 2.0))
    assert result["outcome"] == "ranked"
    assert result["leaders"] == ["api"]
    assert result["score_gap"] == pytest.approx(0.1125)
    lookup = {row["id"]: row for row in result["evidence"]}
    first, second = [lookup[ref] for ref in result["references"]]
    assert first["metric"] == "api_cpu" and second["metric"] == "db_cpu"
    assert first["change"] == 4 and first["threshold"] == pytest.approx(0.15)
    assert first["before_samples"] == first["after_samples"] == 180
    assert first["trend"] == [1.0] * 18 + [5.0] * 18
    assert "throttling" in result["next_checks"][0]["check"]
    assert all(set(step["references"]) <= lookup.keys() for step in result["next_checks"])
    assert result["services"][0]["score"] == first["metric_score"]
    assert "rose" in result["explanation"]


def test_decrease_constant_baseline_and_missing_bin():
    values = series(8.0, 0.0)
    values[:10] = [None] * 10
    result = explain(api_mem=values, db_cpu=series(0.0, 0.0))
    assert "fell" in result["explanation"]
    assert result["score_gap"] is None
    assert result["evidence"][0]["trend"][0] is None
    assert result["evidence"][0]["trend"][-1] == 0
    assert result["services"][1]["status"] == "within_threshold"
    assert result["services"][1]["rank"] is None


def test_tied_scores_preserve_both_hypotheses_and_last_position_rank(tmp_path):
    result = explain(api_diskio=series(0.0, 4.0), db_cpu=series(0.0, 3.0))
    assert result["outcome"] == "tied"
    assert result["leaders"] == ["api", "db"]
    assert result["score_gap"] == 0
    assert [s["rank"] for s in result["services"]] == [2, 2]
    assert len(result["references"]) == 2
    write_reports(tmp_path, [result])
    assert "Tied candidates" in (tmp_path / f"{IDENTIFIER}.html").read_text(encoding="utf-8")


def test_abstention_preserves_unavailable_and_observed_zero(tmp_path):
    result = explain(
        api_cpu=series(1.0, 1.0), db_mem=[float("nan")] * 361, shop_socket=[None] * 61 + [3.0] * 300
    )
    assert result["outcome"] == "abstained"
    assert result["leaders"] == result["references"] == []
    assert [r["score"] for r in result["services"]] == [0.0, None, None]
    assert result["evidence"][1]["before_samples"] == 119
    assert result["evidence"][1]["status"] == "insufficient_samples"
    assert result["next_checks"][0]["references"] == []
    write_reports(tmp_path, [result])
    assert json.loads((tmp_path / f"{IDENTIFIER}.json").read_bytes()) == result


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.targets = set()
        self.links = []

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if "id" in attributes:
            self.targets.add(attributes["id"])
        if tag == "a":
            self.links.append(attributes["href"])


def test_navigation_and_references_are_local_and_text_is_escaped(tmp_path):
    result = explain(**{"<script>_cpu": series(1.0, 3.0)})
    other = diagnose(
        "inc_" + "b" * 32,
        pd.DataFrame({"a_cpu": series(1.0, 2.0), "b_cpu": series(1.0, 4.0)}, index=TIMES),
        ONSET,
    )
    write_reports(tmp_path, [result, other])
    index = json.loads((tmp_path / "index.json").read_bytes())["incidents"]
    assert index[0]["incident_id"] == other["incident_id"]
    for path in tmp_path.glob("*.html"):
        html = path.read_text(encoding="utf-8")
        assert "<script>" not in html
        parser = Links()
        parser.feed(html)
        for href in parser.links:
            if href.startswith("#"):
                assert href[1:] in parser.targets
            else:
                assert (tmp_path / href).is_file()
    assert "&lt;script&gt;" in (tmp_path / "index.html").read_text(encoding="utf-8")


def test_refuse_nonopaque_ids_and_duplicate_output(tmp_path):
    metrics = pd.DataFrame({"a_cpu": series(1.0, 2.0)}, index=TIMES)
    with pytest.raises(ValueError, match="opaque"):
        diagnose("re2ob_shop_cpu_1", metrics, ONSET)
    record = diagnose(IDENTIFIER, metrics, ONSET)
    with pytest.raises(ValueError, match="distinct"):
        write_reports(tmp_path, [record, record])


def test_runner_checks_previous_predictions_and_keeps_labels_private(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import run_re2_diagnosis as runner

    from rootiq.detection.statistical import json_safe_records
    from rootiq.evaluation.re2_test import predict_metrics

    path = Path("data/blind") / IDENTIFIER / "metrics.parquet"
    (tmp_path / path).parent.mkdir(parents=True)
    data = pd.DataFrame({"a_cpu": series(1.0, 2.0)}, index=TIMES)
    data.assign(time=TIMES.as_unit("s").asi8).to_parquet(tmp_path / path, index=False)
    registry = {
        "cases": [
            dict(
                incident_id=IDENTIFIER,
                inject_time=int(ONSET.timestamp()),
                root_cause_service="hidden_label",
                fault="hidden_fault",
                source_case="private_source",
            )
        ],
        "file_sha256": {path.as_posix(): runner.digest(tmp_path / path)},
    }
    saved = tmp_path / runner.PREDICTIONS_PATH
    saved.parent.mkdir(parents=True)
    (tmp_path / runner.REGISTRY_PATH).write_text(json.dumps(registry), encoding="utf-8")
    tables = {
        name: frame.assign(incident_id=IDENTIFIER)
        for name, frame in predict_metrics(data, ONSET).items()
    }
    rankings = json_safe_records(tables["rankings"])
    tables["incident_results"] = pd.DataFrame({"fault": ["hidden_fault"]})
    tables["metric_evidence"]["fault"] = "hidden_fault"
    saved.write_text(json.dumps({"rankings": rankings}), encoding="utf-8")

    def verify(root, *, verify_only):
        assert verify_only
        return {
            "registry_sha256": runner.digest(root / runner.REGISTRY_PATH),
            "predictions_sha256": runner.digest(saved),
            "protocol_sha256": "demo",
        }, tables

    monkeypatch.setattr(runner, "verify_test", verify)
    monkeypatch.setattr("rootiq.diagnosis.predict_metrics", lambda *args: pytest.fail("rescored"))
    runner.run(tmp_path)
    output = tmp_path / runner.REPORT_PATH
    for page in output.iterdir():
        text = page.read_text(encoding="utf-8")
        for forbidden in ("hidden_label", "hidden_fault", "private_source", "inject_time"):
            assert forbidden not in text
    rankings[0]["rank"] = 2
    saved.write_text(json.dumps({"rankings": rankings}), encoding="utf-8")
    with pytest.raises(ValueError, match="disagree"):
        runner.run(tmp_path)


@pytest.mark.parametrize(
    "invalid",
    [
        "duplicate",
        "unsorted",
        "missing_time",
        "missing_onset",
        "naive",
        "infinity",
        "boolean",
        "duplicate_metric",
    ],
)
def test_in_memory_input_cannot_bypass_telemetry_checks(invalid):
    data = pd.DataFrame({"api_cpu": series(1.0, 5.0)}, index=TIMES)
    onset = ONSET
    if invalid == "duplicate":
        data = data.iloc[[0] * 180 + [180] * 180 + [360]]
    elif invalid == "unsorted":
        data = data.iloc[::-1]
    elif invalid == "missing_time":
        data.index = TIMES.delete(1).insert(1, pd.NaT)
    elif invalid == "missing_onset":
        onset = pd.NaT
    elif invalid == "naive":
        onset = ONSET.tz_localize(None)
        data.index = TIMES.tz_localize(None)
    elif invalid == "infinity":
        data.loc[ONSET:, "api_cpu"] = float("inf")
    elif invalid == "boolean":
        data = data.astype(bool)
    else:
        data = pd.concat([data, data], axis=1)
    with pytest.raises(ValueError):
        diagnose(IDENTIFIER, data, onset)


def test_trends_end_before_boundary_and_never_mix_services():
    result = explain(api_cpu=series(1.0, 5.0), db_mem=series(8.0, 1.0))
    trends = {row["service"]: row["trend"] for row in result["evidence"]}
    assert trends["api"] == [1.0] * 18 + [5.0] * 18
    assert trends["db"] == [8.0] * 18 + [1.0] * 18
