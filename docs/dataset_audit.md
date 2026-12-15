# Initial dataset audit

## Measured observations

One development-only RE1 Online Boutique incident was fetched from the official
RCAEval Hugging Face repository and inspected on 13 December 2026.

| Property | Measured value |
| --- | --- |
| Dataset revision | `8b6c06a7a15bcecdbf70b611a13b789c5925dc17` |
| Incident role | Development only; exclude from held-out testing |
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

This stage implements logical label separation, not an operating-system security
boundary. Separate mounts/process permissions are planned for later deployment.

## Network compatibility and exact fallback

The Python HTTP transport and Python-launched curl transfers were reset in this
session. Direct Windows curl transfers with HTTP/1.1 and TLS 1.2 succeeded.
Certificate verification remained enabled. The underlying network cause is not
established.

For a new checkout, run these commands from the project directory after setup:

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

The source case name in these reproduction commands reveals the development
label. Future evaluation incidents must be prepared privately, with opaque IDs
and grouped splits, before being supplied to ranking components.

Source documentation: [official dataset card](https://huggingface.co/datasets/phamquiluan/RCAEval).

## Subsequent development cohort

The next implementation milestone prepared five additional RE1-OB development
incidents from the same pinned revision, for six in total. The original measurements
and hashes above remain unchanged. See `docs/statistical_baseline.md` for the
cohort, protocol, schema differences, and development-only results.
