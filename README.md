# RootIQ

Evidence-based root-cause investigation for recorded microservice incidents.

## Current milestone

Dataset foundation, executed EDA, and a reusable statistical anomaly/ranking
baseline. Six development incidents cover five RE1 Online Boutique fault categories.
A frozen scenario-group split now separates training, validation, and test.
Held-out evaluation, Isolation Forest, graph diagnosis, API, and dashboard remain
future milestones.

The first real incident has been prepared and inspected: 4,201 timestamps, 49
metric columns, and a 70-minute observation window. See the measured
[dataset audit](docs/dataset_audit.md) and its exact acquisition fallback.

## Statistical detection and service ranking

Open the executed [baseline report](reports/generated/statistical_baseline/index.html).
The detector fits past reference bins, requires persistent deviations, preserves
missingness, handles constant-reference changes separately, and exports evidence
and reusable JSON reference states. It receives telemetry only, never labels.

```powershell
.venv\Scripts\python.exe -B scripts/create_scenario_split.py
.venv\Scripts\python.exe -B scripts/run_statistical_baseline.py
```

Development checks place the known source first in five of six cases; the
packet-loss source ranks fourth. Four of six pre-injection checks contain alerts.
These are development findings under a known-onset protocol, not a held-out
accuracy claim or a calibrated production false-alarm rate. The defaults have not
been tuned to hide these limitations.

For a fresh setup, prepare the six privately selected cases first:

```powershell
.\scripts\download_development_set.ps1
```

The script uses the pinned official revision and native Windows HTTP, writes only
inside RootIQ, skips existing files, and prepares opaque incident directories.
All six service/fault scenario groups are reserved for development, including
their other repetitions. See [baseline methods and learning task](docs/statistical_baseline.md).

## Frozen scenario split

The RE1-OB catalogue is assigned to 75 training, 25 validation, and 25 test
incidents (15/5/5 scenario groups). Every repetition and derived window of a
service/fault scenario stays together. All six inspected scenarios are training-only.
All partitions retain all five services and fault categories.

Open the [split audit](reports/generated/scenario_split/index.html) or read the
[protocol guide](docs/scenario_split.md). Assignments are private; public reports
contain aggregate counts. Only six training incidents have telemetry locally.
Validation and test telemetry have not been downloaded or opened.

```powershell
.venv\Scripts\python.exe -B scripts/create_scenario_split.py --verify-only
```

Reruns verify the frozen checksum and input provenance. They refuse changed seeds,
changed exposure records, or a replacement split. The development runner checks
training membership before opening incident telemetry.

## Exploratory data analysis

Open the executed [EDA report](reports/generated/eda_initial/index.html) locally.
It includes a searchable metric table, 12 figures, 9 downloadable CSV tables,
5/10/20-minute sensitivity comparisons, and moving-block uncertainty intervals.
The report describes one development incident; catalogue-wide counts are metadata
context only. No diagnostic accuracy or causal graph is inferred from this EDA.

Regenerate it without any downloads:

```powershell
.venv\Scripts\python.exe -B scripts/run_initial_eda.py
```

The locked environment includes plotting dependencies. For a minimal installation,
install `.[eda]` as well. See [EDA methods and interpretation](docs/eda_workflow.md).

## Windows setup

Run from this directory. Python 3.12 is the initial development interpreter.
Explicit interpreter paths avoid PowerShell activation-policy changes.

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements-lock.txt
.venv\Scripts\python.exe -m pip install -e ".[dev]" --no-deps
.venv\Scripts\python.exe -m pytest
.venv\Scripts\python.exe -m ruff check .
```

## Prepare and inspect one development incident

```powershell
.venv\Scripts\python.exe scripts/download_initial_data.py
.venv\Scripts\python.exe scripts/inspect_initial_data.py
```

Only the case index and one incident's metrics/onset file are downloaded.
The preparation script records an immutable dataset revision and SHA-256 hashes.
Reruns verify existing files instead of replacing the pinned dataset.

If the Python HTTP transport fails on Windows while native curl can reach the
host, use the explicit native transport (HTTP/1.1 with TLS 1.2 for compatibility;
certificate verification remains enabled):

```powershell
.venv\Scripts\python.exe scripts/download_initial_data.py --transport curl
```

On this machine, direct curl transfers succeeded while Python-launched HTTP
transfers were reset. The audit documents direct pinned downloads followed by
`--local-only` preparation. Once prepared, ordinary reruns need no network.

- `data/private/`: source files, labels, injection time, revision, provenance.
- `data/blind/<opaque-id>/`: metric telemetry and label-free incident metadata.
- `reports/generated/initial_data_summary.json`: measured coverage and cadence.

After preparing multiple incidents, use `inspect_initial_data.py --metrics`
with the particular blind `metrics.parquet` path you want to inspect.

Private data is trusted preparation/evaluation input. Diagnosis components must
receive only blind telemetry. This is a logical boundary at this stage; operating
system/container isolation will be added when the API is introduced.

The first incident is explicitly development-only. It must not become a held-out
test incident after its labels and telemetry have been inspected.

## Agreed direction

1. V1: metrics, robust statistics, Isolation Forest, temporal ranking, evaluation.
2. V2: RE2-OB logs/traces, reliable dependency graphs, missing-aware fusion,
   referenced reports, historical replay, API and dashboard.
3. Research extensions: learned ranking, transfer tests, GNNs, live telemetry.

Plan around 120 hours over ten weeks, including learning and debugging. Keep
advanced components conditional on measured benefit. Scores are not probabilities;
dependency relationships and temporal precedence do not establish causation.

## Learning task

See [the first data exercise](docs/first_data_exercise.md) and the EDA report.
The next milestone is acquiring training incidents under the frozen assignment
and comparing a classical multivariate detector. Use validation for model and
threshold selection, and keep test scenarios untouched until final evaluation.

## Sources

- [RCAEval dataset and schema](https://huggingface.co/datasets/phamquiluan/RCAEval)
- [RCAEval paper](https://arxiv.org/abs/2412.17015)
- [Benchmark implementation](https://github.com/phamquiluan/RCAEval)

Dataset acquisition requires network access. Raw data and private labels are
excluded from Git. Preserve upstream licensing notices when redistributing data.
