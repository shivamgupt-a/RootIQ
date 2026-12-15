"""Offline RE2 checks for the development boundary, trace identity and time alignment."""

import json
from pathlib import Path

import pandas as pd
import pytest

from rootiq.data.logs import normalize_logs
from rootiq.data.traces import TRACE_COLUMNS, normalize_spans, parent_links, span_activity
from rootiq.evaluation.re2 import compare_edges, period_evidence, recording_evidence
from rootiq.ranking.dependencies import DependencyGraph

ROOT = Path(__file__).resolve().parents[1]


def raw_spans():
    return pd.DataFrame(
        [
            ("a", "p", None, "frontendservice", 300000, 300000123, 8000, None),
            ("a", "c", "p", "checkoutservice", 300001, 300001000, 1500, 0),
            ("a", "d", "c", "checkoutservice", 300001, 300001100, 20, 1),
            ("b", "c", "p", "cartservice", 300002, 300002000, 500, None),
            ("b", "q", "0000000000000000", "cartservice", 300003, 300003000, 1, None),
        ],
        columns=TRACE_COLUMNS,
    )


def raw_logs():
    return pd.DataFrame(
        {
            "timestamp": [299, 300, 600],
            "container_name": ["cartservice"] * 3,
            "message": ["sent 42 to 10.0.0.1", "sent 25 to 10.0.0.2", "failed 25 to 10.0.0.2"],
        }
    )


def metrics():
    times = pd.date_range("1970-01-01", periods=601, freq="s", tz="UTC")
    return pd.DataFrame(1.0, index=times, columns=["cartservice_cpu", "cartservice_socket"])


def test_template_ids_group_volatile_values_and_drop_text():
    logs = normalize_logs(raw_logs())
    assert logs.columns.tolist() == ["time", "service", "template_id"]
    assert logs.template_id.str.fullmatch("[0-9a-f]{64}").all()
    assert logs.template_id[0] == logs.template_id[1] != logs.template_id[2]
    assert logs.time[1] == pd.Timestamp(300, unit="s", tz="UTC")
    with pytest.raises(ValueError, match="integer epoch"):
        normalize_logs(raw_logs().assign(timestamp=1.5))


def test_join_requires_parent_in_same_trace_and_preserves_orphans():
    spans = normalize_spans(raw_spans())
    assert spans.start[0].microsecond == 123
    assert spans.end[1] - spans.start[1] == pd.Timedelta(microseconds=1500)
    links = parent_links(spans)
    assert len(links) == 3
    assert links.loc[links.trace_id.eq("b"), "caller"].isna().all()
    report = recording_evidence(metrics(), normalize_logs(raw_logs()), spans, metrics().index[300])
    assert report["recordings"].unresolved_parents.item() == 1
    assert report["recordings"].no_parent_id.item() == 2
    assert report["trace_edges"].caller.item() == "frontendservice"
    assert report["trace_edges"].p95_duration_ms.item() == 1.5
    for table in report.values():
        assert {"trace_id", "parent_span_id", "span_id", "message"}.isdisjoint(table.columns)


@pytest.mark.parametrize(
    "field,value,reason",
    [
        ("spanID", "c", "unique"),
        ("parentSpanID", "p", "own parent"),
        ("duration", -1, "microsecond"),
        ("startTimeMillis", 300001, "microsecond"),
        ("serviceName", " ", "complete"),
    ],
)
def test_invalid_span_data_is_rejected(field, value, reason):
    data = raw_spans()
    data.at[0, field] = value
    with pytest.raises(ValueError, match=reason):
        normalize_spans(data)


@pytest.mark.parametrize("dtype", ["float64", "Int64"])
def test_unknown_status_cannot_create_errors_or_successes(dtype):
    spans = pd.DataFrame(
        {
            "service": ["a", "a", "a", "b"],
            "status_code": pd.Series([None, 0, 2, None], dtype=dtype),
            "duration_us": [100, 110, 130, 220],
        }
    )
    stats = span_activity(spans, ["service"]).set_index("service")
    assert stats.loc["a", "status_known"] == 2
    assert stats.loc["a", "error_spans"] == 1
    assert stats.loc["a", "error_rate_known"] == 0.5
    assert stats.loc["b", "status_known"] == 0
    assert pd.isna(stats.loc["b", "error_spans"])
    assert pd.isna(stats.loc["b", "error_rate_known"])


def test_known_onset_windows_exclude_crossing_spans_and_late_messages():
    m = metrics()
    spans = normalize_spans(raw_spans())
    onset, end = m.index[300], m.index[-1]
    spans["start"] = [m.index[299], m.index[299], onset, m.index[599], end]
    spans["end"] = [onset, m.index[301], m.index[301], end + pd.Timedelta("1us"), end]
    spans["service"] = "checkoutservice"
    activity, patterns = period_evidence(m, normalize_logs(raw_logs()), spans, onset)
    assert patterns.messages.tolist() == [1, 1]
    cart = activity.loc[activity.service.eq("cartservice")]
    assert cart.metric_columns_observed.tolist() == [2, 2]
    assert cart.spans.isna().all()
    checkout = activity.loc[activity.service.eq("checkoutservice")]
    assert checkout.spans.tolist() == [1, 1]
    assert checkout.messages.isna().all()
    with pytest.raises(ValueError, match="cover"):
        period_evidence(m.iloc[5:], normalize_logs(raw_logs()), spans, onset)


def test_alias_is_comparison_only_and_does_not_count_an_incident_twice():
    graph = DependencyGraph.from_config(
        json.loads((ROOT / "configs/online_boutique_topology.json").read_text(encoding="utf-8"))
    )
    edges = pd.DataFrame(
        {
            "caller": ["frontendservice", "frontendservice", "frontend", "other"],
            "callee": ["checkoutservice"] * 4,
            "incident_id": ["i", "j", "i", "j"],
            "spans": [2, 3, 5, 8],
        }
    )
    comparison = compare_edges(edges, graph)
    assert edges.caller[0] == "frontendservice"
    matched = comparison.loc[
        comparison.caller.eq("frontend") & comparison.callee.eq("checkoutservice")
    ]
    assert matched.incidents_observed.tolist() == [1, 2]
    assert matched.cross_service_children.tolist() == [5, 10]
    assert comparison.loc[comparison.caller.eq("other"), "in_reference"].eq(False).all()
    assert comparison.groupby("comparison").in_reference.sum().tolist() == [16, 16]


@pytest.fixture
def cohort(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    import prepare_re2_development_set as prep

    raw = tmp_path / "data/private/raw"
    raw.mkdir(parents=True)
    name = "re2ob_cartservice_cpu_1"
    catalogue = pd.DataFrame(
        [
            {
                "case": name,
                "dataset": "RE2-OB",
                "repetition": 1,
                "root_cause_service": "cartservice",
                "fault": "cpu",
                "inject_time": 300,
                "has_logs": True,
                "has_traces": True,
                "n_logs": 3,
                "n_traces": 5,
                "n_timesteps": 601,
                "n_metrics": 2,
                "time_start": 0,
                "time_end": 600,
                "normal_timesteps": 300,
            }
        ]
    )
    catalogue.to_parquet(raw / "cases.parquet", index=False)
    prep.publish_json(
        raw.parent / "initial_incident.json",
        {
            "dataset_revision": "a" * 40,
            "file_sha256": {"data/private/raw/cases.parquet": prep.digest(raw / "cases.parquet")},
        },
    )
    (tmp_path / "configs").mkdir()
    prep.publish_json(
        tmp_path / "configs/re2_development.json",
        {
            "dataset": "RE2-OB",
            "repetition": 1,
            "scenarios": [{"service": "cartservice", "fault": "cpu"}],
        },
    )
    plan = prep.development_plan(tmp_path, freeze=True)
    source = raw / name
    source.mkdir()
    metrics().assign(time=range(601)).to_parquet(source / "metrics.parquet", index=False)
    raw_logs().to_parquet(source / "logs.parquet", index=False)
    raw_spans().to_parquet(source / "traces.parquet", index=False)
    return prep, plan, source


def test_re2_reuses_blind_exports_and_verify_only_never_recreates_ids(tmp_path, cohort):
    prep, plan, source = cohort
    registry = prep.prepare(tmp_path, plan)
    assert len(registry["file_sha256"]) == 7
    assert prep.prepare(tmp_path, plan, verify_only=True) == registry
    blind = tmp_path / "data/blind" / registry["cases"][0]["incident_id"]
    assert "message" not in pd.read_parquet(blind / "logs.parquet").columns
    assert source.name not in (blind / "incident.json").read_text(encoding="utf-8")
    ids = tmp_path / "data/private/re2_development_ids.json"
    ids.unlink()
    with pytest.raises(FileNotFoundError):
        prep.prepare(tmp_path, plan, verify_only=True)
    assert not ids.exists()


def test_frozen_config_drift_and_misbound_logs_are_rejected(tmp_path, cohort):
    prep, plan, source = cohort
    raw_logs().assign(timestamp=800).to_parquet(source / "logs.parquet", index=False)
    with pytest.raises(ValueError, match="outside"):
        prep.prepare(tmp_path, plan)
    settings = tmp_path / "configs/re2_development.json"
    settings.write_bytes(settings.read_bytes() + b" ")
    with pytest.raises(ValueError, match="pinned"):
        prep.development_plan(tmp_path, freeze=True)
    assert prep.read_json(tmp_path / prep.PLAN_PATH) == plan


def test_existing_blind_copy_is_never_overwritten(tmp_path, cohort):
    prep, plan, _ = cohort
    registry = prep.prepare(tmp_path, plan)
    blind = tmp_path / "data/blind" / registry["cases"][0]["incident_id"]
    path = blind / "logs.parquet"
    wrong = normalize_logs(raw_logs().assign(message="completely different"))
    wrong.to_parquet(path, index=False)
    changed_hash = prep.digest(path)
    prep.publish_parquet(path, normalize_logs(raw_logs()))
    assert prep.digest(path) == changed_hash
    with pytest.raises(ValueError, match="projected source"):
        prep.prepare(tmp_path, plan, verify_only=True)
    assert prep.digest(path) == changed_hash


def test_offline_report_reconciles_counts_and_does_not_export_source_identifiers(
    tmp_path, cohort, monkeypatch
):
    import run_re2_evidence as runner

    prep, plan, _ = cohort
    prep.prepare(tmp_path, plan)
    topology = Path("configs/online_boutique_topology.json")
    (tmp_path / topology).write_bytes((ROOT / topology).read_bytes())
    monkeypatch.setattr(runner, "ROOT", tmp_path)
    runner.main()
    output = tmp_path / "reports/generated/re2_evidence"
    summary = prep.read_json(output / "summary.json")
    assert summary["totals"]["messages"] == 3
    assert summary["totals"]["spans"] == 5
    assert summary["totals"]["cross_service_children"] == 1
    assert summary["reference_matches"] == {"exact": 0, "frontend_alias": 1}
    page = (output / "index.html").read_text(encoding="utf-8")
    assert "&lt;NA&gt;" not in page
    assert "—" in page
    for csv in output.glob("*.csv"):
        assert f'href="{csv.name}"' in page
        assert {"message", "trace_id", "span_id", "parent_span_id", "source_case"}.isdisjoint(
            pd.read_csv(csv).columns
        )
