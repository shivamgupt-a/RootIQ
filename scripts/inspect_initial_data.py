"""Inspect blind metric data without opening the private label store."""

import argparse
import json
from pathlib import Path

from rootiq.data import load_metrics, summarize_metrics

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--metrics", type=Path, help="A prepared metrics.parquet file")
    parser.add_argument("--cutoff", help="Inclusive ISO timestamp with timezone")
    args = parser.parse_args()
    paths = (
        [args.metrics] if args.metrics else sorted((ROOT / "data/blind").glob("*/metrics.parquet"))
    )
    if len(paths) != 1:
        parser.error(
            "Select exactly one metrics file using --metrics, or prepare the first incident."
        )

    frame = load_metrics(paths[0], observation_end=args.cutoff)
    summary = summarize_metrics(frame)
    destination = ROOT / "reports/generated/initial_data_summary.json"
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(summary, indent=2, allow_nan=False), encoding="utf-8")
    print(f"Observed timestamps: {summary['n_timestamps']}")
    print(f"Metric columns: {summary['n_metrics']}")
    print(f"UTC interval: {summary['time_start']} to {summary['time_end']}")
    print(f"Loaded frame memory: {summary['memory_bytes']:,} bytes")
    print(f"Full coverage and per-metric cadence report: {destination}")


if __name__ == "__main__":
    main()
