"""Balanced service/fault holdouts for the 5 by 6 RE2 Online Boutique catalogue."""

import hashlib
import itertools
import json
from pathlib import Path

import pandas as pd

from rootiq.evaluation.splits import (
    ASSIGNMENT_COLUMNS,
    freeze_split,
    load_frozen_split,
    require_training_cases,
    scenario_key,
)

SPLIT_PATH = Path("data/private/splits/re2_ob_v1.json")
CONFIG_PATH = Path("configs/re2_scenario_split.json")
PLAN_PATH = Path("data/private/re2_development_plan.json")
INDEX_PATH = Path("data/private/raw/cases.parquet")
GROUP_COUNTS = {"train": 18, "validation": 6, "test": 6}
GROUP_COLUMNS = ["dataset", "root_cause_service", "fault"]
CATALOGUE_COLUMNS = ["case", *GROUP_COLUMNS, "repetition"]


def _check_grid(rows: pd.DataFrame) -> None:
    if (
        len(rows) != 90
        or rows.isna().any().any()
        or not rows.dataset.eq("RE2-OB").all()
        or not rows.source_case.is_unique
        or rows.root_cause_service.nunique() != 5
        or rows.fault.nunique() != 6
        or not pd.api.types.is_integer_dtype(rows.repetition)
        or not rows.repetition.isin([1, 2, 3]).all()
        or rows.duplicated([*GROUP_COLUMNS, "repetition"]).any()
    ):
        raise ValueError("Expected the complete RE2-OB grid with 90 unique incidents.")
    for row in rows.itertuples(index=False):
        key = scenario_key(row.dataset, row.root_cause_service, row.fault)
        expected = f"re2ob_{row.root_cause_service}_{row.fault}_{row.repetition}"
        if row.scenario_group != key or row.source_case != expected:
            raise ValueError("RE2 scenario or source case disagrees with its metadata.")


def validate_assignment(rows: pd.DataFrame, forced: set[str]) -> None:
    if set(rows.columns) != set(ASSIGNMENT_COLUMNS):
        raise ValueError("Unexpected RE2 assignment fields.")
    _check_grid(rows)
    if rows.groupby("scenario_group").partition.nunique().ne(1).any():
        raise ValueError("RE2 repetitions cross partition boundaries.")
    groups = rows.drop_duplicates("scenario_group")
    if not forced <= set(groups.loc[groups.partition.eq("train"), "scenario_group"]):
        raise ValueError("Inspected RE2 scenarios must remain in training.")
    for partition, count in GROUP_COUNTS.items():
        part = groups.loc[groups.partition.eq(partition)]
        service_counts = [3, 3, 4, 4, 4] if partition == "train" else [1, 1, 1, 1, 2]
        if (
            len(part) != count
            or sorted(part.root_cause_service.value_counts()) != service_counts
            or sorted(part.fault.value_counts()) != [count // 6] * 6
        ):
            raise ValueError(f"Unbalanced service or fault coverage in RE2 {partition}.")


def build_scenario_assignment(index, forced, *, seed=42):
    """Pick one service per fault per holdout, with different repeated services."""
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise ValueError("The RE2 split seed must be an integer.")
    if not set(CATALOGUE_COLUMNS).issubset(index.columns):
        raise ValueError("Missing RE2 split metadata.")
    rows = index.loc[index.dataset.eq("RE2-OB"), CATALOGUE_COLUMNS].rename(
        columns={"case": "source_case"}
    )
    rows["scenario_group"] = [
        scenario_key(row.dataset, row.root_cause_service, row.fault) for row in rows.itertuples()
    ]
    _check_grid(rows)
    if not forced <= set(rows.scenario_group):
        raise ValueError("Inspected RE2 scenario absent from the catalogue.")
    services = sorted(rows.root_cause_service.unique())
    faults = sorted(rows.fault.unique())
    # Every holdout needs six scenarios covering five services. Exactly one repeats.
    candidates = []
    for chosen in itertools.product(services, repeat=len(faults)):
        if len(set(chosen)) != len(services):
            continue
        groups = frozenset(
            scenario_key("RE2-OB", service, fault)
            for service, fault in zip(chosen, faults, strict=True)
        )
        if groups.isdisjoint(forced):
            repeated = next(service for service in chosen if chosen.count(service) == 2)
            candidates.append((groups, repeated))

    def ordered(partition):
        def key(candidate):
            data = json.dumps([seed, partition, sorted(candidate[0])], separators=(",", ":"))
            return hashlib.sha256(data.encode()).digest()

        return sorted(candidates, key=key)

    tests = ordered("test")
    for validation, repeated in ordered("validation"):
        for test, other in tests:
            if repeated != other and validation.isdisjoint(test):
                rows["partition"] = [
                    "validation" if key in validation else "test" if key in test else "train"
                    for key in rows.scenario_group
                ]
                result = rows[ASSIGNMENT_COLUMNS].sort_values("source_case", ignore_index=True)
                validate_assignment(result, forced)
                return result
    raise ValueError("Inspected groups prevent balanced RE2 validation and test partitions.")


def project_split(root: Path, *, freeze=False) -> dict:
    """Reconstruct the exact manifest from pinned metadata on every verification."""
    config = json.loads((root / CONFIG_PATH).read_text(encoding="utf-8"))
    if (
        config.get("schema_version") != 1
        or config.get("dataset") != "RE2-OB"
        or config.get("algorithm") != "balanced_re2_scenarios_v1"
        or config.get("group_counts") != GROUP_COUNTS
        or config.get("group_columns") != GROUP_COLUMNS
    ):
        raise ValueError("Unsupported RE2 split protocol.")
    plan = json.loads((root / PLAN_PATH).read_text(encoding="utf-8"))
    provenance = {}
    for name, path in [
        ("index_sha256", INDEX_PATH),
        ("exposure_sha256", PLAN_PATH),
        ("configuration_sha256", CONFIG_PATH),
        ("development_config_sha256", Path("configs/re2_development.json")),
    ]:
        with (root / path).open("rb") as stream:
            provenance[name] = hashlib.file_digest(stream, "sha256").hexdigest()
    if (
        plan["purpose"] != "re2_development_only"
        or plan["index_sha256"] != provenance["index_sha256"]
        or plan["config_sha256"] != provenance["development_config_sha256"]
    ):
        raise ValueError("RE2 development plan disagrees with the catalogue or configuration.")
    forced = {case["scenario_group"] for case in plan["cases"]}
    if len(forced) != 3 or len(plan["cases"]) != 3:
        raise ValueError("Expected three distinct inspected RE2 scenarios.")
    index = pd.read_parquet(root / INDEX_PATH, columns=CATALOGUE_COLUMNS)
    assignment = build_scenario_assignment(index, forced, seed=config["seed"])
    by_case = assignment.set_index("source_case").scenario_group
    if any(by_case.get(c["source_case"]) != c["scenario_group"] for c in plan["cases"]):
        raise ValueError("An inspected RE2 incident disagrees with its recorded scenario.")
    manifest = {
        "schema_version": 1,
        "protocol": config,
        "dataset_revision": plan["dataset_revision"],
        "provenance": provenance,
        "forced_train_groups": sorted(forced),
        "assignments": assignment.to_dict("records"),
    }
    require_training_cases(manifest, [case["source_case"] for case in plan["cases"]])
    path = root / SPLIT_PATH
    if freeze:
        return freeze_split(path, manifest, validator=validate_assignment)
    saved = load_frozen_split(path, validator=validate_assignment)
    if saved != manifest:
        raise ValueError("The frozen RE2 split differs from the current protocol or inputs.")
    return saved
