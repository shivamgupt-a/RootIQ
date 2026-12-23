# Reproducing the RCAEval experiments

[Documentation](README.md) · [Development replay](#development-replay) · [RE1](#re1-detector-selection) · [RE2](#re2-service-ranking) · [RE3](#re3-automatic-replay) · [Verification](#verify-both-final-evaluations-offline)

Run these commands in PowerShell from the repository root after
[installing Python dependencies](README.md#windows-setup). Downloading
[RCAEval](https://huggingface.co/datasets/phamquiluan/RCAEval) requires
network access. The [synthetic demo](../README.md#quickstart) needs no
research data.

| Goal | Required steps |
| --- | --- |
| Inspect a single incident | [Initial data](#initial-data) |
| Replay the nine development recordings | Initial data, both development sets and [development replay](#development-replay) |
| Recreate all studies | Follow this page in order. Freeze each plan before downloading its evaluation recordings. |
| Check existing local results | [Offline verification](#verify-both-final-evaluations-offline) and [replay checks](checkpoint.md#repeat-the-local-audit) |

The scripts keep original labels, injection times, split assignments and
checksums under `data/private/`. Scoring uses telemetry under opaque IDs in
`data/blind/`. Reports are generated in `reports/generated/`. Keep these
directories local. If a verification step fails, inspect the named inputs
before continuing. Replacing the saved records can invalidate the comparison.

## Initial data

Download the pinned catalog and one RE1 Online Boutique incident. Inspect
the 49 metrics across 4,201 timestamps, then generate the exploratory report.

```powershell
.\.venv\Scripts\python.exe -B scripts/download_initial_data.py --revision 8b6c06a7a15bcecdbf70b611a13b789c5925dc17
.\.venv\Scripts\python.exe -B scripts/inspect_initial_data.py
.\.venv\Scripts\python.exe -B scripts/run_initial_eda.py
```

Open `reports/generated/eda_initial/index.html` for coverage, sensitivity
checks and supporting tables. The [dataset audit](dataset_audit.md)
documents a direct download fallback. If Python's HTTP transport fails
on Windows, the downloader also supports native curl.

```powershell
.\.venv\Scripts\python.exe -B scripts/download_initial_data.py --transport curl --revision 8b6c06a7a15bcecdbf70b611a13b789c5925dc17
```

Resume with inspection and [exploratory analysis](eda_workflow.md) after
the download succeeds. Once multiple incidents exist, pass `--metrics`
and the specific blind Parquet path to `inspect_initial_data.py`.

## RE1 development and split

Prepare the six development cases before creating the scenario split.
The split keeps all repetitions of an inspected scenario in training.

```powershell
.\scripts\download_development_set.ps1
.\.venv\Scripts\python.exe -B scripts/create_scenario_split.py
.\.venv\Scripts\python.exe -B scripts/run_statistical_baseline.py
.\.venv\Scripts\python.exe -B scripts/create_scenario_split.py --verify-only
```

The [statistical baseline](statistical_baseline.md) placed the injected
service first in five development cases and fourth in the packet-loss case.
The [split](scenario_split.md) assigns 75 recordings to training, 25 to
validation and 25 to testing.

## RE2 logs and traces

The RE2 development plan selects three scenarios from the pinned catalog.
The [evidence study](re2_evidence.md) compares measurements, log messages
and trace spans around a known onset.

```powershell
.\.venv\Scripts\python.exe -B scripts/prepare_re2_development_set.py --freeze-plan
.\scripts\download_training_set.ps1 -Partition Re2Development
.\.venv\Scripts\python.exe -B scripts/run_re2_evidence.py
```

## RE2 scenario split

```powershell
.\.venv\Scripts\python.exe -B scripts/create_re2_scenario_split.py
.\.venv\Scripts\python.exe -B scripts/create_re2_scenario_split.py --verify-only
```

The [RE2 split](re2_evidence.md#frozen-scenario-split) assigns 54 recordings
to training, 18 to validation and 18 to testing. Each service and fault
combination has three repetitions in one partition.

## Development replay

With both development sets and splits prepared, generate the blind archive.
The two optional studies compare notification policies and cooldowns.

```powershell
.\.venv\Scripts\python.exe -B scripts/run_replay.py
Start-Process ".\reports\generated\replay\index.html"
.\.venv\Scripts\python.exe -B scripts/run_alert_study.py
.\.venv\Scripts\python.exe -B scripts/study_cooldown.py
```

The [replay guide](replay.md) explains the clock and matching rule. Use
the [recorded dashboard](README.md#run-the-dashboard) to inspect individual
alerts. The [alert study](alert_study.md) and [cooldown comparison](checkpoint.md#cooldown-experiment)
use these same nine recordings. They are exploratory.

## RE1 detector selection

### Training comparison

```powershell
.\scripts\download_training_set.ps1
.\.venv\Scripts\python.exe -B scripts/prepare_training_set.py --verify-only
.\.venv\Scripts\python.exe -B scripts/run_training_comparison.py
```

Both detectors fit four minutes of each incident's own history. The
statistical detector ranked the injected service first in 53/75 training
recordings and Isolation Forest in 37/75. See the
[comparison protocol](scenario_split.md#training-comparison) for coverage
rules and uncertainty estimates.

### Validation and detector selection

```powershell
.\.venv\Scripts\python.exe -B scripts/prepare_validation_set.py --freeze-plan
.\scripts\download_training_set.ps1 -Partition Validation
.\.venv\Scripts\python.exe -B scripts/run_validation_selection.py
```

The [selection protocol](scenario_split.md#validation-selection) compares
12 configurations. The selected setting reduced pre-injection checks with
alerts from 23 to 9 while retaining 20/25 first-place hits on validation.
The optional [dependency study](dependency_study.md) uses the selected
configuration on training data.

```powershell
.\.venv\Scripts\python.exe -B scripts/run_dependency_study.py
```

### Final test evaluation

```powershell
.\.venv\Scripts\python.exe -B scripts/prepare_test_set.py --freeze-plan
.\scripts\download_training_set.ps1 -Partition Test
.\.venv\Scripts\python.exe -B scripts/run_test_evaluation.py
```

Both statistical settings ranked the root first in 19/25 test incidents
and in the top three in all 25. Pre-injection checks with alerts fell
from 21 to 8. See the [test results](scenario_split.md#final-test-evaluation)
or open `reports/generated/test_evaluation/index.html` locally.

## RE2 service ranking

### RE2 training data

```powershell
.\scripts\download_training_set.ps1 -Partition Re2Training
.\.venv\Scripts\python.exe -B scripts/prepare_re2_training_set.py --verify-only
.\.venv\Scripts\python.exe -B scripts/run_re2_training_audit.py
```

The downloader reuses the three development recordings. The
[coverage audit](re2_evidence.md#training-preparation) checks metrics,
logs and traces in matched three-minute windows.

### Evidence fusion and temporal ranking

```powershell
.\.venv\Scripts\python.exe -B scripts/run_re2_fusion.py
.\.venv\Scripts\python.exe -B scripts/run_re2_temporal_graph.py
```

Read the [evidence fusion](re2_fusion.md) and [temporal graph](re2_temporal_graph.md)
studies before interpreting the graph's one-incident advantage on training.

### Validation

```powershell
.\.venv\Scripts\python.exe -B scripts/freeze_re2_validation.py --freeze-plan
.\.venv\Scripts\python.exe -B scripts/freeze_re2_validation.py --verify-only
.\scripts\download_training_set.ps1 -Partition Re2Validation
.\.venv\Scripts\python.exe -B scripts/run_re2_validation.py
```

The [validation protocol](re2_validation.md) requires a strict improvement
to select the graph. Both eligible methods ranked the injected service
first in all 18 validation recordings, so metrics alone advanced to testing.

### Final test and diagnoses

```powershell
.\.venv\Scripts\python.exe -B scripts/freeze_re2_test.py --freeze-plan
.\.venv\Scripts\python.exe -B scripts/freeze_re2_test.py --verify-only
.\scripts\download_training_set.ps1 -Partition Re2Test
.\.venv\Scripts\python.exe -B scripts/run_re2_test.py
.\.venv\Scripts\python.exe -B scripts/run_re2_diagnosis.py
```

The [final test](re2_test.md) records 217 service rankings across 18
incidents. Open `reports/generated/re2_diagnosis/index.html` for the
[evidence reports](diagnosis.md). The first incident has the smallest
gap between its two leading scores.

## Verify both final evaluations offline

After both test runs, the verifier recomputes 50 RE1 predictions and 217
RE2 rankings. It checks for duplicate IDs, repeated metric files and
scenarios crossing partitions within each dataset. It also reports
cross-dataset overlap.

```powershell
.\.venv\Scripts\python.exe -B scripts/verify_evaluations.py
```

When all reports exist, use the following command in place of the previous
one. It also checks six RE1 test exports, ten RE2 test exports and 38 RE2
diagnosis files. The verifier renders temporary copies in `.cache/` and
leaves the originals intact.

```powershell
.\.venv\Scripts\python.exe -B scripts/verify_evaluations.py --reports
```

The original RE1 report command can reuse locked predictions. Use the
verifier to check their contents against the source measurements.

## RE3 automatic replay

The independent study requires the six completed RE1 and RE2 registries.
The second study reuses the 30 Online Boutique recordings and adds 30
Sock Shop recordings. Run the [independent replay](independent_replay.md#reproduce-and-verify)
before the [published comparison](published_benchmark.md#reproduce).

```powershell
.\.venv\Scripts\python.exe -B scripts/run_independent_replay.py --freeze
.\scripts\download_independent_replay.ps1
.\.venv\Scripts\python.exe -B scripts/run_independent_replay.py

.\.venv\Scripts\python.exe -B scripts/run_published_benchmark.py --freeze
.\scripts\download_independent_replay.ps1 -Benchmark
.\.venv\Scripts\python.exe -B scripts/run_published_benchmark.py
```

For a completed workspace, follow the [offline audit](checkpoint.md#repeat-the-local-audit)
to check predictions, timelines and reports without downloading data again.
