# First data exercise

## Goal

Understand one recorded incident before selecting an anomaly detector.

Telemetry ko system ka health record samjho: numerical metrics batate hain ki
behaviour kab aur kitna change hua. Abhi hum cause predict nahi kar rahe.

## What the loader does

1. Reads only the metrics Parquet file.
2. Requires numeric Unix-second timestamps and numeric measurements.
3. Converts timestamps to UTC and sorts them.
4. Rejects ambiguous duplicate times and infinite values.
5. Preserves missing observations instead of assuming zero or healthy behaviour.
6. Optionally returns observations only through an inclusive, timezone-aware cutoff.

An observed interval is calculated separately for each metric. Table timestamps
can be the union of several series, so table cadence alone can be misleading.

## Your task

Run the inspection script and open its JSON report. Answer:

1. How many timestamps and metric columns are present?
2. Which five metrics have the highest missing fraction?
3. Do all metrics have the same observed sampling interval?
4. Which measurements are constant, and which are entirely missing?
5. Why would filling every missing measurement with zero change the interpretation?
6. Why are root-cause labels and source case names stored outside the blind incident?

Missing observations mean 'not measured here', not 'the service was healthy'.
Zero can be a valid measurement, so those two conditions must remain distinct.

## Next checkpoint

Identify service prefixes and metric families, then plot selected measurements.
Read injection time only in the development EDA/evaluation context. It will be
an explicit oracle input in known-onset experiments and withheld in detected-onset
experiments. Keep the inspected development incident out of final test data.
