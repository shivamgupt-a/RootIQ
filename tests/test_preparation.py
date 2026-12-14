"""Verify the preparation boundary with an offline miniature source dataset."""

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

from rootiq.data import load_metrics
from rootiq.evaluation.development import verify_development_inputs


@pytest.mark.parametrize("local_only", [False, True])
def test_preparation_separates_labels_and_checks_pinned_files(
    tmp_path: Path, monkeypatch, local_only: bool
) -> None:
    script = Path(__file__).resolve().parents[1] / "scripts/download_initial_data.py"
    spec = importlib.util.spec_from_file_location("prepare_test", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    private = tmp_path / "data/private"
    raw = private / "raw"
    raw.mkdir(parents=True)
    source_case = "re1ob_servicea_cpu_1"
    source = raw / source_case
    source.mkdir()
    pd.DataFrame(
        {
            "case": [source_case],
            "dataset": ["RE1-OB"],
            "root_cause_service": ["servicea"],
            "fault": ["cpu"],
            "repetition": [1],
            "inject_time": [2],
        }
    ).to_parquet(raw / "cases.parquet", index=False)
    pd.DataFrame({"time": [1, 2, 3], "servicea_cpu": [1.0, 8.0, 9.0]}).to_parquet(
        source / "metrics.parquet", index=False
    )
    (source / "inject_time.txt").write_text("2", encoding="utf-8")

    monkeypatch.setattr(module, "ROOT", tmp_path)
    monkeypatch.setattr(module, "PRIVATE", private)
    monkeypatch.setattr(module, "BLIND", tmp_path / "data/blind")
    monkeypatch.setattr(module, "MANIFEST", private / "initial_incident.json")
    monkeypatch.setattr(
        module,
        "HfApi",
        lambda **_: SimpleNamespace(dataset_info=lambda _: SimpleNamespace(sha="a" * 40)),
    )
    monkeypatch.setattr(module, "hf_hub_download", lambda **kwargs: raw / kwargs["filename"])
    arguments = [str(script)]
    if local_only:
        arguments.extend(["--local-only", "--revision", "a" * 40])
    monkeypatch.setattr("sys.argv", arguments)

    module.main()
    provenance = json.loads(module.MANIFEST.read_text(encoding="utf-8"))
    blind = module.BLIND / provenance["incident_id"]
    metadata = json.loads((blind / "incident.json").read_text(encoding="utf-8"))
    assert set(metadata) == {"incident_id", "application", "schema_version", "modalities"}
    assert source_case not in blind.name
    assert provenance["ground_truth"]["root_cause_service"] == "servicea"
    pd.testing.assert_frame_equal(
        load_metrics(source / "metrics.parquet"), load_metrics(blind / "metrics.parquet")
    )

    # An existing preparation must be reusable entirely offline.
    def unexpected_network(**kwargs):
        raise AssertionError("Rerun attempted to access the network")

    monkeypatch.setattr(module, "HfApi", unexpected_network)
    module.main()
    wrong_truth = {**provenance["ground_truth"], "inject_time": 3}
    with pytest.raises(ValueError, match="labels"):
        verify_development_inputs(tmp_path, {**provenance, "ground_truth": wrong_truth})
    with pytest.raises(ValueError, match="inventory"):
        verify_development_inputs(tmp_path, {**provenance, "incident_id": "inc_" + "a" * 32})
    mapping = private / "training_ids.json"
    mapping.write_text(json.dumps({source_case: "inc_" + "b" * 32}), encoding="utf-8")
    with pytest.raises(ValueError, match="mapping"):
        verify_development_inputs(tmp_path, provenance)
    mapping.write_text(json.dumps({source_case: provenance["incident_id"]}), encoding="utf-8")
    (blind / "incident.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="Missing or changed prepared file"):
        module.main()
