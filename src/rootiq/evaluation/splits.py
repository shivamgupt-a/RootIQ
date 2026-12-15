"""A metadata-only, balanced scenario split for RCAEval RE1 Online Boutique.

The inspected catalogue forms a 5-service by 5-fault grid with five repetitions
per scenario. Two disjoint balanced matchings provide validation/test scenarios.
This protocol holds out service/fault combinations, not entire services or faults.
"""

import hashlib
import itertools
import json
from pathlib import Path

import pandas as pd

GROUP_COUNTS = {"train": 15, "validation": 5, "test": 5}
ASSIGNMENT_COLUMNS = [
    "source_case",
    "dataset",
    "root_cause_service",
    "fault",
    "repetition",
    "scenario_group",
    "partition",
]


def scenario_key(dataset: str, service: str, fault: str) -> str:
    parts = (dataset, service, fault)
    if any(not isinstance(value, str) or not value or "|" in value for value in parts):
        raise ValueError("Scenario identifiers must be nonempty strings without '|'.")
    return "|".join(parts)


def validate_assignment(assignment: pd.DataFrame, forced_train_groups: set[str]) -> None:
    """Verify complete coverage, balanced groups, and repetition isolation."""
    if not set(ASSIGNMENT_COLUMNS).issubset(assignment.columns):
        raise ValueError("Missing split assignment fields.")
    if len(assignment) != 125 or assignment[ASSIGNMENT_COLUMNS].isna().any().any():
        raise ValueError("Expected 125 nonmissing RE1-OB case assignments.")
    if not assignment.source_case.is_unique or not assignment.dataset.eq("RE1-OB").all():
        raise ValueError("Case IDs must be unique and belong to RE1-OB.")
    if not assignment.partition.isin(GROUP_COUNTS).all():
        raise ValueError("Unknown partition.")
    expected_groups = [
        scenario_key(row.dataset, row.root_cause_service, row.fault)
        for row in assignment.itertuples()
    ]
    if assignment.scenario_group.tolist() != expected_groups:
        raise ValueError("Scenario keys disagree with their metadata.")
    grouped = assignment.groupby("scenario_group", observed=True)
    if not grouped.partition.nunique().eq(1).all():
        raise ValueError("Scenario repetitions cross partition boundaries.")
    if len(grouped) != 25 or not grouped.size().eq(5).all():
        raise ValueError("Expected 25 scenarios with five repetitions each.")
    if any(set(group.repetition) != {1, 2, 3, 4, 5} for _, group in grouped):
        raise ValueError("Repetitions must be exactly 1 through 5 in every scenario.")
    groups = assignment.drop_duplicates("scenario_group")
    services, faults = set(groups.root_cause_service), set(groups.fault)
    if len(services) != 5 or len(faults) != 5:
        raise ValueError("This protocol requires five services and five fault types.")
    for partition, expected in GROUP_COUNTS.items():
        selected = groups.loc[groups.partition.eq(partition)]
        if len(selected) != expected:
            raise ValueError("Unexpected scenario count in a partition.")
        if set(selected.root_cause_service) != services or set(selected.fault) != faults:
            raise ValueError("Every partition must cover all services and fault types.")
        per_category = 3 if partition == "train" else 1
        if (
            not selected.groupby("root_cause_service").size().eq(per_category).all()
            or not selected.groupby("fault").size().eq(per_category).all()
        ):
            raise ValueError("Partition category balance is invalid.")
    if not forced_train_groups <= set(groups.loc[groups.partition.eq("train"), "scenario_group"]):
        raise ValueError("Inspected scenarios must remain in training.")


def build_scenario_assignment(
    index: pd.DataFrame, forced_train_groups: set[str], *, seed: int = 42
) -> pd.DataFrame:
    """Assign the complete grid without consulting telemetry or model outcomes."""
    required = {"case", "dataset", "root_cause_service", "fault", "repetition"}
    if not required.issubset(index.columns):
        raise ValueError("Catalogue schema is missing split metadata.")
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise ValueError("The seed must be an integer.")
    selected = index.loc[index.dataset.eq("RE1-OB"), sorted(required)].copy()
    if selected.empty or selected.isna().any().any() or not selected["case"].is_unique:
        raise ValueError("Missing, duplicate, or empty catalogue entries.")
    selected["scenario_group"] = [
        scenario_key(row.dataset, row.root_cause_service, row.fault)
        for row in selected.itertuples()
    ]
    groups = set(selected.scenario_group)
    services, faults = sorted(selected.root_cause_service.unique()), sorted(selected.fault.unique())
    if len(services) != 5 or len(faults) != 5 or len(groups) != 25 or len(selected) != 125:
        raise ValueError("This split supports the verified complete 5x5 RE1-OB catalogue only.")
    if not forced_train_groups <= groups:
        raise ValueError("An inspected scenario is absent from this catalogue.")
    matchings = []
    for permutation in itertools.permutations(faults):
        matching = frozenset(
            scenario_key("RE1-OB", service, fault)
            for service, fault in zip(services, permutation, strict=True)
        )
        if not matching.intersection(forced_train_groups):
            matchings.append(matching)

    def ordering(matching, partition):
        text = json.dumps([seed, partition, sorted(matching)], separators=(",", ":"))
        return hashlib.sha256(text.encode()).hexdigest()

    chosen = None
    for validation in sorted(matchings, key=lambda matching: ordering(matching, "validation")):
        candidates = [matching for matching in matchings if not matching.intersection(validation)]
        if candidates:
            test = min(candidates, key=lambda matching: ordering(matching, "test"))
            chosen = validation, test
            break
    if chosen is None:
        raise ValueError("Inspected-group constraints prevent a balanced validation/test split.")
    validation, test = chosen
    selected["partition"] = [
        "validation" if group in validation else "test" if group in test else "train"
        for group in selected.scenario_group
    ]
    selected = selected.rename(columns={"case": "source_case"})
    assignment = selected[ASSIGNMENT_COLUMNS].sort_values("source_case").reset_index(drop=True)
    validate_assignment(assignment, forced_train_groups)
    return assignment


def canonical_json(value: dict) -> str:
    return json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n"


def load_frozen_split(path: Path, *, validator=validate_assignment) -> dict:
    """Validate both the digest and split invariants; this is not tamper-proof storage."""
    contents = path.read_bytes()
    expected = path.with_suffix(path.suffix + ".sha256").read_text(encoding="utf-8").strip()
    if hashlib.sha256(contents).hexdigest() != expected:
        raise ValueError("Frozen split checksum mismatch.")
    saved = json.loads(contents)
    if saved.get("schema_version") != 1:
        raise ValueError("Unsupported split manifest version.")
    validator(pd.DataFrame(saved["assignments"]), set(saved["forced_train_groups"]))
    return saved


def verified_project_split(root: Path) -> dict:
    """Check the immutable assignment and the three inputs used to build it."""
    private = root / "data/private"
    saved = load_frozen_split(private / "splits/re1_ob_v1.json")
    for key, path in [
        ("exposure_sha256", private / "development_selection.json"),
        ("configuration_sha256", root / "configs/scenario_split.json"),
        ("index_sha256", private / "raw/cases.parquet"),
    ]:
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != saved["provenance"][key]:
                raise ValueError("Split inputs changed after freezing.")
    return saved


def freeze_split(path: Path, manifest: dict, *, validator=validate_assignment) -> dict:
    """Create once; reruns verify equality and refuse changed inputs or reshuffling."""
    validator(pd.DataFrame(manifest["assignments"]), set(manifest["forced_train_groups"]))
    if path.exists():
        existing = load_frozen_split(path, validator=validator)
        if existing != manifest:
            raise ValueError("Frozen split differs; refusing to overwrite or reshuffle it.")
        return existing
    checksum = path.with_suffix(path.suffix + ".sha256")
    if checksum.exists():
        raise ValueError("Frozen manifest missing. Refusing to replace its checksum.")
    path.parent.mkdir(parents=True, exist_ok=True)
    contents = canonical_json(manifest)
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(contents)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    with checksum.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(digest + "\n")
    return load_frozen_split(path, validator=validator)


def require_training_cases(manifest: dict, source_cases: list[str]) -> None:
    """Fail closed if a development/training run requests held-out or unknown cases."""
    if not source_cases or len(set(source_cases)) != len(source_cases):
        raise ValueError("Training case IDs must be nonempty and unique.")
    roles = {row["source_case"]: row["partition"] for row in manifest["assignments"]}
    if any(roles.get(name) != "train" for name in source_cases):
        raise ValueError("Development run requested a validation, test, or unknown case.")
