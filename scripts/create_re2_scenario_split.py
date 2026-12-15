"""Freeze or verify the RE2-OB split using catalogue and registry metadata only."""

import argparse
from pathlib import Path

import pandas as pd
from prepare_re2_development_set import REGISTRY_PATH, development_cases, development_plan
from prepare_training_set import digest, read_json

from rootiq.evaluation.re2_splits import GROUP_COUNTS, INDEX_PATH, SPLIT_PATH, project_split
from rootiq.evaluation.splits import canonical_json, require_training_cases

ROOT = Path(__file__).resolve().parents[1]


def audit(root: Path, *, verify_only: bool):
    plan = development_plan(root)
    cases = development_cases(root, plan, read_json(root / REGISTRY_PATH))
    inspected = [case["source_case"] for case in cases]
    manifest = project_split(root, freeze=not verify_only)
    require_training_cases(manifest, inspected)
    rows = pd.DataFrame(manifest["assignments"])
    groups = rows.drop_duplicates("scenario_group")
    counts = []
    for name in GROUP_COUNTS:
        part = rows.loc[rows.partition.eq(name)]
        counts.append(
            {
                "partition": name,
                "scenarios": part.scenario_group.nunique(),
                "incidents": len(part),
                "services": part.root_cause_service.nunique(),
                "faults": part.fault.nunique(),
                "inspected_incidents": int(part.source_case.isin(inspected).sum()),
            }
        )

    # Keep duration and availability out of the assignment algorithm.
    catalogue = pd.read_parquet(
        root / INDEX_PATH,
        columns=["dataset", "has_logs", "has_traces", "time_start", "time_end", "inject_time"],
    )
    catalogue = catalogue.loc[catalogue.dataset.eq("RE2-OB")]
    before = catalogue.inject_time - catalogue.time_start
    after = catalogue.time_end - catalogue.inject_time
    summary = {
        "dataset": "RE2-OB",
        "dataset_revision": manifest["dataset_revision"],
        "split_sha256": digest(root / SPLIT_PATH),
        "seed": manifest["protocol"]["seed"],
        "partitions": counts,
        "reserved_scenarios": len(manifest["forced_train_groups"]),
        "reserved_incidents": int(rows.scenario_group.isin(manifest["forced_train_groups"]).sum()),
        "catalogue_with_logs_and_traces": int((catalogue.has_logs & catalogue.has_traces).sum()),
        "catalogue_window_coverage": {
            f"{minutes}_minutes_each_side": int(
                (before.ge(minutes * 60) & after.ge(minutes * 60)).sum()
            )
            for minutes in (3, 5)
        },
        "minimum_seconds_after_injection": int(after.min()),
    }
    tables = {"partition_counts": pd.DataFrame(counts)}
    for column, label in [("root_cause_service", "service"), ("fault", "fault")]:
        table = pd.crosstab(groups[column], groups.partition).reindex(columns=list(GROUP_COUNTS))
        tables[f"{label}_scenario_counts"] = table.rename_axis(label).reset_index()
    return summary, tables


def write_report(output: Path, summary: dict, tables: dict):
    output.mkdir(parents=True, exist_ok=True)
    (output / "summary.json").write_text(canonical_json(summary), encoding="utf-8")
    for name, frame in tables.items():
        frame.to_csv(output / f"{name}.csv", index=False)

    def table(name):
        frame = tables[name].rename(columns=lambda col: col.replace("_", " ").capitalize())
        return f'<div class="scroll">{frame.to_html(index=False, border=0)}</div>'

    coverage = summary["catalogue_window_coverage"]
    page = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>RootIQ · RE2 scenario split</title>
<style>
body{{font:16px/1.55 system-ui;color:#20394b;max-width:960px;margin:auto;padding:24px}}
table{{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}}
td,th{{padding:9px;border-bottom:1px solid #dbe6ec;text-align:right}}
td:first-child,th:first-child{{text-align:left}}thead{{background:#edf5f7}}
.scroll{{overflow:auto}}code{{overflow-wrap:anywhere}}a{{color:#086878}}
</style></head><body>
<h1>RE2 Online Boutique scenario split</h1>
<p>90 incidents across 30 combinations of service and fault. All three repetitions
of a scenario stay together, including their metrics, logs, traces and derived windows.
The {summary["reserved_scenarios"]} inspected scenarios reserve
{summary["reserved_incidents"]} incidents for training.</p>
{table("partition_counts")}
<p>Each holdout tests six new combinations of familiar services and faults.
The split uses catalogue metadata only. No model performance was measured.</p>
<h2>Scenarios per service</h2>
{table("service_scenario_counts")}
<h2>Scenarios per fault</h2>
{table("fault_scenario_counts")}
<h2>Observation windows</h2>
<p>The catalogue lists logs and traces for {summary["catalogue_with_logs_and_traces"]} incidents.
The timestamp ranges cover five minutes on each side of injection for
{coverage["5_minutes_each_side"]} incidents and three minutes for
{coverage["3_minutes_each_side"]}. The shortest recording ends
{summary["minimum_seconds_after_injection"]} seconds after injection.
These ranges do not guarantee complete measurements. No incident was removed.</p>
<h2>Reproducibility</h2>
<p>Seed {summary["seed"]}. The SHA-256 digest of the private manifest is
<code>{summary["split_sha256"]}</code>.</p>
<p><a href="partition_counts.csv">Partitions</a> ·
<a href="service_scenario_counts.csv">Services</a> ·
<a href="fault_scenario_counts.csv">Faults</a> ·
<a href="summary.json">Summary</a></p></body></html>"""
    (output / "index.html").write_text(page, encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify-only", action="store_true", help="Read only, without publishing.")
    args = parser.parse_args()
    summary, tables = audit(ROOT, verify_only=args.verify_only)
    print(tables["partition_counts"].to_string(index=False))
    print("Verified RE2 split", summary["split_sha256"])
    if not args.verify_only:
        output = ROOT / "reports/generated/re2_scenario_split"
        write_report(output, summary, tables)
        print(output / "index.html")


if __name__ == "__main__":
    main()
