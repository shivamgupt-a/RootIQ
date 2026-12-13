"""Validate repetition isolation and protection of inspected scenarios."""

import copy
import hashlib
import importlib.util
import json
from pathlib import Path

import pandas as pd
import pytest

from rootiq.evaluation.splits import (
    build_scenario_assignment,
    freeze_split,
    load_frozen_split,
    require_training_cases,
    scenario_key,
    validate_assignment,
)


def catalogue() -> pd.DataFrame:
    rows = []
    for service in ("a", "b", "c", "d", "e"):
        for fault in ("cpu", "mem", "delay", "loss", "disk"):
            for repetition in range(1, 6):
                rows.append(
                    {
                        "case": f"{service}_{fault}_{repetition}",
                        "dataset": "RE1-OB",
                        "root_cause_service": service,
                        "fault": fault,
                        "repetition": repetition,
                    }
                )
    return pd.DataFrame(rows)


def inspected() -> set[str]:
    return {
        scenario_key("RE1-OB", service, fault)
        for service, fault in [
            ("a", "cpu"),
            ("b", "cpu"),
            ("b", "mem"),
            ("c", "delay"),
            ("d", "loss"),
            ("e", "disk"),
        ]
    }


def manifest() -> dict:
    result = build_scenario_assignment(catalogue(), inspected())
    return {
        "schema_version": 1,
        "forced_train_groups": sorted(inspected()),
        "assignments": json.loads(result.to_json(orient="records")),
    }


def test_all_repetitions_are_together_and_inspected_groups_are_training_only() -> None:
    result = build_scenario_assignment(catalogue(), inspected())
    assert result.groupby("scenario_group").partition.nunique().eq(1).all()
    assert result.loc[result.scenario_group.isin(inspected()), "partition"].eq("train").all()
    assert result.groupby("partition").size().to_dict() == {
        "test": 25,
        "train": 75,
        "validation": 25,
    }
    assert result.source_case.nunique() == 125


def test_every_partition_has_balanced_service_and_fault_coverage() -> None:
    result = build_scenario_assignment(catalogue(), inspected())
    groups = result.drop_duplicates("scenario_group")
    for partition, target in [("train", 3), ("validation", 1), ("test", 1)]:
        selected = groups.loc[groups.partition.eq(partition)]
        assert selected.groupby("root_cause_service").size().eq(target).all()
        assert selected.groupby("fault").size().eq(target).all()


def test_assignment_is_reproducible_when_input_rows_are_reordered() -> None:
    first = build_scenario_assignment(catalogue(), inspected(), seed=42)
    shuffled = catalogue().sample(frac=1, random_state=5)
    pd.testing.assert_frame_equal(first, build_scenario_assignment(shuffled, inspected(), seed=42))


def test_telemetry_values_and_model_outcomes_cannot_influence_assignment() -> None:
    original = catalogue()
    first = build_scenario_assignment(original, inspected())
    original["fake_accuracy"] = range(len(original))
    original["n_metrics"] = 999
    pd.testing.assert_frame_equal(first, build_scenario_assignment(original, inspected()))


def test_missing_or_duplicate_cases_are_rejected() -> None:
    with pytest.raises(ValueError):
        build_scenario_assignment(catalogue().iloc[:-1], inspected())
    duplicated = catalogue()
    duplicated.loc[1, "case"] = duplicated.loc[0, "case"]
    with pytest.raises(ValueError, match="duplicate"):
        build_scenario_assignment(duplicated, inspected())


def test_impossible_or_unknown_inspected_group_constraints_fail_clearly() -> None:
    forced = {
        scenario_key("RE1-OB", "a", fault) for fault in ("cpu", "mem", "delay", "loss", "disk")
    }
    with pytest.raises(ValueError, match="prevent"):
        build_scenario_assignment(catalogue(), forced)
    with pytest.raises(ValueError, match="absent"):
        build_scenario_assignment(catalogue(), {"RE1-OB|unknown|cpu"})


def test_repetition_crossing_partitions_is_detected() -> None:
    result = build_scenario_assignment(catalogue(), inspected())
    result.loc[0, "partition"] = "test" if result.loc[0, "partition"] != "test" else "train"
    with pytest.raises(ValueError, match="cross"):
        validate_assignment(result, inspected())


def test_frozen_split_is_idempotent_and_refuses_replacement(tmp_path: Path) -> None:
    path = tmp_path / "split.json"
    value = manifest()
    freeze_split(path, value)
    original_bytes = path.read_bytes()
    assert freeze_split(path, value) == load_frozen_split(path)
    assert original_bytes == path.read_bytes()
    changed = copy.deepcopy(value)
    changed["seed"] = 123
    with pytest.raises(ValueError, match="refusing"):
        freeze_split(path, changed)
    assert original_bytes == path.read_bytes()


def test_split_checksum_detects_manual_edits(tmp_path: Path) -> None:
    path = tmp_path / "split.json"
    freeze_split(path, manifest())
    path.write_text(path.read_text() + " ", encoding="utf-8")
    with pytest.raises(ValueError, match="checksum"):
        load_frozen_split(path)


@pytest.mark.parametrize("partition", ["validation", "test"])
def test_training_guard_rejects_held_out_cases(partition: str) -> None:
    value = manifest()
    protected = next(
        row["source_case"] for row in value["assignments"] if row["partition"] == partition
    )
    with pytest.raises(ValueError, match="validation, test"):
        require_training_cases(value, [protected])


def test_training_guard_rejects_unknown_and_duplicate_ids() -> None:
    value = manifest()
    train = next(row["source_case"] for row in value["assignments"] if row["partition"] == "train")
    require_training_cases(value, [train])
    with pytest.raises(ValueError):
        require_training_cases(value, ["not_in_catalogue"])
    with pytest.raises(ValueError, match="unique"):
        require_training_cases(value, [train, train])


@pytest.mark.parametrize("partition", ["validation", "test"])
def test_baseline_runner_checks_membership_before_opening_telemetry(
    tmp_path: Path, monkeypatch, partition: str
) -> None:
    script = Path(__file__).resolve().parents[1] / "scripts/run_statistical_baseline.py"
    spec = importlib.util.spec_from_file_location("guarded_baseline", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    private = tmp_path / "data/private"
    (private / "raw").mkdir(parents=True)
    (tmp_path / "configs").mkdir()
    metadata_files = {
        "exposure_sha256": private / "development_selection.json",
        "configuration_sha256": tmp_path / "configs/scenario_split.json",
        "index_sha256": private / "raw/cases.parquet",
    }
    for path in metadata_files.values():
        path.write_bytes(b"metadata-only fixture")
    value = manifest()
    value["dataset_revision"] = "fixture-revision"
    value["provenance"] = {
        key: hashlib.sha256(path.read_bytes()).hexdigest() for key, path in metadata_files.items()
    }
    freeze_split(private / "splits/re1_ob_v1.json", value)
    protected = next(
        row["source_case"] for row in value["assignments"] if row["partition"] == partition
    )
    (private / "development_set.json").write_text(
        json.dumps(
            {
                "purpose": "development_only",
                "dataset_revision": "fixture-revision",
                "cases": [{"source_case": protected, "incident_id": "inc_forbidden"}],
                "file_sha256": {"data/blind/inc_forbidden/metrics.parquet": "0" * 64},
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(module, "ROOT", tmp_path)
    original_checksum = module.checksum

    def checked_checksum(path):
        if path.name == "metrics.parquet":
            raise AssertionError("Held-out telemetry was opened before membership validation")
        return original_checksum(path)

    monkeypatch.setattr(module, "checksum", checked_checksum)
    with pytest.raises(ValueError, match="validation, test"):
        module.load_development_cases()
