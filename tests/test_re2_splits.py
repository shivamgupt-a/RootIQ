"""Exercise the RE2 split offline without preparing any incident telemetry."""

import hashlib
import json
from pathlib import Path

import pandas as pd
import pytest

from rootiq.evaluation.re2_splits import (
    CONFIG_PATH,
    INDEX_PATH,
    PLAN_PATH,
    SPLIT_PATH,
    build_scenario_assignment,
    project_split,
    validate_assignment,
)
from rootiq.evaluation.splits import require_training_cases, scenario_key

ROOT = Path(__file__).resolve().parents[1]
SERVICES = ("a", "b", "c", "d", "e")
FAULTS = ("cpu", "mem", "loss", "delay", "disk", "socket")
INSPECTED = (("a", "cpu"), ("b", "delay"), ("c", "socket"))
FORCED = {scenario_key("RE2-OB", service, fault) for service, fault in INSPECTED}


def catalogue():
    return pd.DataFrame(
        {
            "dataset": "RE2-OB",
            "case": f"re2ob_{service}_{fault}_{rep}",
            "root_cause_service": service,
            "fault": fault,
            "repetition": rep,
        }
        for service in SERVICES
        for fault in FAULTS
        for rep in (1, 2, 3)
    )


def test_coverage_and_inspected_repetitions():
    result = build_scenario_assignment(catalogue(), FORCED)
    assert result.groupby("partition").size().to_dict() == {
        "train": 54,
        "validation": 18,
        "test": 18,
    }
    assert result.groupby("scenario_group").partition.nunique().eq(1).all()
    reserved = result.loc[result.scenario_group.isin(FORCED)]
    assert len(reserved) == 9 and reserved.partition.eq("train").all()
    groups = result.drop_duplicates("scenario_group")
    for name, part in groups.groupby("partition"):
        target = 3 if name == "train" else 1
        assert part.fault.value_counts().to_dict() == dict.fromkeys(FAULTS, target)
        assert set(part.root_cause_service) == set(SERVICES)
        counts = part.root_cause_service.value_counts()
        assert counts.max() - counts.min() == 1
    for name in ("validation", "test"):
        case = result.loc[result.partition.eq(name), "source_case"].iloc[0]
        with pytest.raises(ValueError, match="validation, test"):
            require_training_cases({"assignments": result.to_dict("records")}, [case])


def test_order_other_datasets_and_measurement_counts_do_not_affect_membership():
    index = catalogue()
    extra = index.assign(dataset="RE1-OB")
    shuffled = pd.concat([index, extra]).sample(frac=1, random_state=17)
    shuffled["n_logs"] = range(len(shuffled))
    pd.testing.assert_frame_equal(
        build_scenario_assignment(index, FORCED), build_scenario_assignment(shuffled, FORCED)
    )


def test_missing_duplicate_and_mislabelled_repetitions():
    index = catalogue()
    with pytest.raises(ValueError, match="complete"):
        build_scenario_assignment(index.iloc[1:], FORCED)
    with pytest.raises(ValueError, match="complete"):
        build_scenario_assignment(pd.concat([index.iloc[1:], index.iloc[[1]]]), FORCED)
    index.loc[0, "case"] = "re2ob_wrong_cpu_1"
    with pytest.raises(ValueError, match="source case"):
        build_scenario_assignment(index, FORCED)


def test_unknown_or_impossible_training_constraints():
    with pytest.raises(ValueError, match="absent"):
        build_scenario_assignment(catalogue(), {"RE2-OB|missing|cpu"})
    all_cpu = {scenario_key("RE2-OB", service, "cpu") for service in SERVICES}
    with pytest.raises(ValueError, match="prevent"):
        build_scenario_assignment(catalogue(), all_cpu)


def test_crossing_repetitions_and_held_out_development_rejected():
    rows = build_scenario_assignment(catalogue(), FORCED)
    held_out = rows.loc[rows.partition.eq("test")].iloc[0]
    with pytest.raises(ValueError, match="remain in training"):
        validate_assignment(rows, FORCED | {held_out.scenario_group})
    rows.loc[held_out.name, "partition"] = "train"
    with pytest.raises(ValueError, match="cross"):
        validate_assignment(rows, FORCED)


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    import create_re2_scenario_split as runner
    import prepare_re2_development_set as prep

    def write(relative, data):
        (tmp_path / relative).write_text(json.dumps(data), encoding="utf-8")

    (tmp_path / CONFIG_PATH.parent).mkdir()
    (tmp_path / CONFIG_PATH).write_bytes((ROOT / CONFIG_PATH).read_bytes())
    write(
        "configs/re2_development.json",
        {
            "dataset": "RE2-OB",
            "repetition": 1,
            "scenarios": [{"service": s, "fault": f} for s, f in INSPECTED],
        },
    )
    index = catalogue().assign(
        time_start=0,
        inject_time=720,
        time_end=1440,
        n_timesteps=1441,
        has_logs=True,
        has_traces=True,
        n_logs=15,
        n_traces=20,
    )
    index.loc[:1, "time_end"] = [929, 1003]
    (tmp_path / INDEX_PATH.parent).mkdir(parents=True)
    index.to_parquet(tmp_path / INDEX_PATH, index=False)
    write(
        "data/private/initial_incident.json",
        {
            "dataset_revision": "a" * 40,
            "file_sha256": {INDEX_PATH.as_posix(): runner.digest(tmp_path / INDEX_PATH)},
        },
    )
    plan = prep.development_plan(tmp_path, freeze=True)
    ids = {c["source_case"]: f"inc_{i:032x}" for i, c in enumerate(plan["cases"])}
    write("data/private/re2_development_ids.json", ids)
    write(
        prep.REGISTRY_PATH,
        {
            "purpose": plan["purpose"],
            "dataset_revision": plan["dataset_revision"],
            "plan_sha256": runner.digest(tmp_path / PLAN_PATH),
            "cases": [{**c, "incident_id": ids[c["source_case"]]} for c in plan["cases"]],
        },
    )
    return runner


def test_offline_audit_is_reproducible_and_exports_only_counts(project, tmp_path, monkeypatch):
    original = pd.read_parquet

    def metadata_only(path, **kwargs):
        assert path == tmp_path / INDEX_PATH
        return original(path, **kwargs)

    monkeypatch.setattr(pd, "read_parquet", metadata_only)
    with pytest.raises(FileNotFoundError):
        project.audit(tmp_path, verify_only=True)
    assert not (tmp_path / SPLIT_PATH).exists()
    summary, tables = project.audit(tmp_path, verify_only=False)
    assert summary["reserved_incidents"] == 9
    assert summary["catalogue_window_coverage"] == {
        "3_minutes_each_side": 90,
        "5_minutes_each_side": 88,
    }
    path = tmp_path / SPLIT_PATH
    before = path.stat().st_mtime_ns
    assert project.audit(tmp_path, verify_only=True)[0] == summary
    assert project.audit(tmp_path, verify_only=False)[0] == summary
    assert path.stat().st_mtime_ns == before
    output = tmp_path / "reports"
    project.write_report(output, summary, tables)
    for file in output.iterdir():
        text = file.read_text(encoding="utf-8")
        assert "re2ob_" not in text and "inc_" not in text and "RE2-OB|" not in text


def test_changed_seed_cannot_reshuffle_or_open_development_files(project, tmp_path):
    project.audit(tmp_path, verify_only=False)
    path = tmp_path / SPLIT_PATH
    frozen = path.read_bytes()
    config = project.read_json(tmp_path / CONFIG_PATH)
    (tmp_path / CONFIG_PATH).write_text(json.dumps({**config, "seed": 7}), encoding="utf-8")
    with pytest.raises(ValueError, match="differs"):
        project.development_plan(tmp_path)
    with pytest.raises(ValueError, match="refusing"):
        project_split(tmp_path, freeze=True)
    assert path.read_bytes() == frozen


def test_registry_drift_blocks_freezing(project, tmp_path):
    path = tmp_path / project.REGISTRY_PATH
    registry = project.read_json(path)
    registry["cases"][0]["incident_id"] = "inc_" + "f" * 32
    path.write_text(json.dumps(registry), encoding="utf-8")
    with pytest.raises(ValueError, match="registry"):
        project.audit(tmp_path, verify_only=False)
    assert not (tmp_path / SPLIT_PATH).exists()


def test_invalid_registry_does_not_create_ids_or_a_split(project, tmp_path):
    ids = tmp_path / "data/private/re2_development_ids.json"
    ids.unlink()
    (tmp_path / project.REGISTRY_PATH).write_text("null", encoding="utf-8")
    with pytest.raises(ValueError, match="registry"):
        project.audit(tmp_path, verify_only=True)
    assert not ids.exists() and not (tmp_path / SPLIT_PATH).exists()


def test_manifest_edits_and_missing_manifest_are_detected(project, tmp_path):
    project.audit(tmp_path, verify_only=False)
    path = tmp_path / SPLIT_PATH
    checksum = path.with_suffix(".json.sha256")
    original = checksum.read_bytes()
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(ValueError, match="checksum"):
        project_split(tmp_path)
    path.unlink()
    with pytest.raises(ValueError, match="manifest missing"):
        project_split(tmp_path, freeze=True)
    assert checksum.read_bytes() == original and not path.exists()


def test_even_rehashed_holdout_swap_disagrees_with_seed(project, tmp_path):
    project.audit(tmp_path, verify_only=False)
    path = tmp_path / SPLIT_PATH
    manifest = project.read_json(path)
    for row in manifest["assignments"]:
        if row["partition"] != "train":
            row["partition"] = "validation" if row["partition"] == "test" else "test"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    path.with_suffix(".json.sha256").write_text(hashlib.sha256(path.read_bytes()).hexdigest())
    with pytest.raises(ValueError, match="differs"):
        project_split(tmp_path)


def test_training_download_plan_uses_exact_frozen_partition(project, tmp_path):
    from prepare_re2_training_set import training_plan

    project.audit(tmp_path, verify_only=False)
    split, names, dev = training_plan(tmp_path)
    expected = {row["source_case"] for row in split["assignments"] if row["partition"] == "train"}
    assert len(names) == 54 and set(names) == expected
    assert {c["source_case"] for c in dev["cases"]} <= expected
    path = tmp_path / SPLIT_PATH
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(ValueError, match="checksum"):
        training_plan(tmp_path)


@pytest.fixture
def reviewed_plan(project, tmp_path, monkeypatch):
    """Use the real metadata reconstruction and stand in for the 378 training files."""
    import freeze_re2_validation as runner

    project.audit(tmp_path, verify_only=False)
    split = project_split(tmp_path)
    scoring = "scoring.py"
    (tmp_path / scoring).write_bytes(b"# unchanged")
    (tmp_path / runner.REGISTRY_PATH).write_bytes(b"{}")
    monkeypatch.setattr(runner, "PROTECTED_FILES", (scoring,))

    def training(root, *, verify_only):
        assert verify_only
        return {"split_sha256": runner.digest(root / SPLIT_PATH)}

    monkeypatch.setattr(runner, "prepare", training)
    runner.publish_json(tmp_path / runner.PROTOCOL_PATH, runner.protocol(tmp_path, split))
    return runner, split


def test_freeze_and_verify_exact_assignments_without_holdout_reads(
    reviewed_plan, tmp_path, monkeypatch
):
    runner, split = reviewed_plan
    path = tmp_path / runner.PLAN_PATH
    original = pd.read_parquet

    def metadata_only(file, **kwargs):
        assert file == tmp_path / INDEX_PATH
        return original(file, **kwargs)

    monkeypatch.setattr(pd, "read_parquet", metadata_only)
    with pytest.raises(FileNotFoundError, match="Missing RE2 validation"):
        runner.validation_plan(tmp_path)
    assert not path.exists()
    frozen = runner.validation_plan(tmp_path, freeze=True)
    assert frozen["assignments"] == [
        r for r in split["assignments"] if r["partition"] == "validation"
    ]
    assert len(frozen["assignments"]) == 18
    created = path.stat().st_mtime_ns
    # Later acquisition must not prevent checking the existing plan.
    holdout = tmp_path / "data/private/raw" / frozen["assignments"][0]["source_case"]
    holdout.mkdir()
    (holdout / "metrics.parquet").write_bytes(b"must never be parsed")
    assert (
        runner.validation_plan(tmp_path) == runner.validation_plan(tmp_path, freeze=True) == frozen
    )
    assert path.stat().st_mtime_ns == created
    path.unlink()
    with pytest.raises(ValueError, match="acquisition"):
        runner.validation_plan(tmp_path, freeze=True)
    assert not path.exists()


@pytest.mark.parametrize("partition", ["validation", "test"])
def test_early_acquisition_blocks_first_freeze(reviewed_plan, tmp_path, partition):
    runner, split = reviewed_plan
    name = next(r["source_case"] for r in split["assignments"] if r["partition"] == partition)
    (tmp_path / "data/private/raw" / name).mkdir()
    with pytest.raises(ValueError, match="acquisition"):
        runner.validation_plan(tmp_path, freeze=True)
    assert not (tmp_path / runner.PLAN_PATH).exists()


@pytest.mark.parametrize("change", ["code", "public", "private", "registry"])
def test_existing_validation_plan_refuses_drift(reviewed_plan, tmp_path, change):
    runner, _ = reviewed_plan
    runner.validation_plan(tmp_path, freeze=True)
    path = tmp_path / runner.PLAN_PATH
    target = {
        "code": "scoring.py",
        "public": runner.PROTOCOL_PATH,
        "private": runner.PLAN_PATH,
        "registry": runner.REGISTRY_PATH,
    }[change]
    file = tmp_path / target
    file.write_bytes(file.read_bytes() + b" ")
    saved = path.read_bytes()
    for freeze in (True, False):
        with pytest.raises(ValueError, match="protocol|plan differs"):
            runner.validation_plan(tmp_path, freeze=freeze)
        assert path.read_bytes() == saved
