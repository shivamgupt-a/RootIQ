# RCAEval data quality and provenance

## Measured observations

One development-only RE1 Online Boutique incident was fetched from the official
RCAEval Hugging Face repository and inspected on 13 December 2026.

| Property | Measured value |
| --- | --- |
| Dataset revision | `8b6c06a7a15bcecdbf70b611a13b789c5925dc17` |
| Incident role | Development only, excluded from held-out testing |
| Timestamps | 4,201 |
| Metric columns | 49 |
| UTC start | 2023-05-27 15:16:28 |
| UTC end | 2023-05-27 16:26:28 |
| Duration | 70 minutes |
| Median observed interval | 1 second for all 49 series |
| Series with missing measurements | 0 |
| Constant series | `PassthroughCluster_load`, `PassthroughCluster_error`, `frontend_error` |
| In-memory frame size | 1,680,400 bytes, including index |
| Downloaded source files | 399,191 bytes total |

These observations apply to this incident only. They do not establish the
cadence, missingness, or feature set of every RCAEval incident.

## Verification

- Raw and blind telemetry round-trip to exactly equal loaded DataFrames.
- The blind manifest contains only incident ID, application, schema version,
  and available modalities.
- Root-cause labels, source case name, injection time, hashes, and dataset
  revision remain in `data/private/initial_incident.json`.
- Rerunning preparation verifies existing hashes without querying the network.
- This initial audit preceded the [training comparison](scenario_split.md#training-comparison).

The preparation scripts separate telemetry from labels in the file layout.
A local process still has the permissions of the user running it. The
[container build](release.md#run-the-full-stack) excludes the dataset.

## Inspecting a recording

The [metric loader](../src/rootiq/data/metrics.py) converts Unix timestamps
to UTC, sorts observations and rejects duplicate timestamps and infinite
measurements. It preserves missing values. A zero reading is an observation,
while a missing value gives no evidence about service health.

Inspect the cadence of each metric separately. A table can combine series
that report at different intervals. To inspect a specific recording, run
`scripts/inspect_initial_data.py --metrics` with its blind Parquet path.
The report lists per-metric coverage, sampling intervals and constant series.

## Manual download fallback

Start with the [standard downloader](experiments.md#initial-data). If the
HTTP transport fails on Windows, the commands below fetch the same pinned
files directly with curl. Use an empty destination to avoid overwriting
existing inputs. Certificate verification stays enabled.

Run from the repository root after [Python setup](README.md#windows-setup).

```powershell
$rootiqRevision = '8b6c06a7a15bcecdbf70b611a13b789c5925dc17'
$rootiqBase = "https://huggingface.co/datasets/phamquiluan/RCAEval/resolve/$rootiqRevision"
New-Item -ItemType Directory -Path data/private/raw/re1ob_adservice_cpu_1 -Force

curl.exe --fail --location --http1.1 --tls-max 1.2 --output data/private/raw/cases.parquet "$rootiqBase/cases.parquet"
curl.exe --fail --location --http1.1 --tls-max 1.2 --output data/private/raw/re1ob_adservice_cpu_1/metrics.parquet "$rootiqBase/re1ob_adservice_cpu_1/metrics.parquet"
curl.exe --fail --location --http1.1 --tls-max 1.2 --output data/private/raw/re1ob_adservice_cpu_1/inject_time.txt "$rootiqBase/re1ob_adservice_cpu_1/inject_time.txt"

.\.venv\Scripts\python.exe scripts/download_initial_data.py --local-only --revision $rootiqRevision
.\.venv\Scripts\python.exe scripts/inspect_initial_data.py
```

Only continue to preparation after all three curl commands succeed. The local
preparation path validates file contents and index/onset agreement, then records
their hashes. It does not independently authenticate manually supplied files, so
obtain them from the pinned official URLs above.

The source name in these commands identifies the fault in a development
recording. The evaluation pipeline assigns opaque IDs and keeps all
repetitions of this scenario in training. See the
[RCAEval dataset card](https://huggingface.co/datasets/phamquiluan/RCAEval)
for the source schema.

## Development cohort

The [statistical baseline](statistical_baseline.md) extends this audit to
six development recordings from the same pinned revision. The
[scenario split](scenario_split.md) documents how the remaining recordings
were assigned to training, validation and test partitions.
