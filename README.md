# RootIQ

RootIQ helps engineers decide which microservice to inspect first. Replay a
recorded incident, see when the detector raised an alert and inspect the
measurements behind each service rank. When the evidence is insufficient,
RootIQ leaves the alert unranked.

[Read the project case study](docs/portfolio.md) ·
[See the dashboard](docs/assets/checkout-replay.png) ·
[Review performance measurements](docs/performance.md)

![Synthetic checkout CPU rises at 04:00. RootIQ alerts at 04:30 and ranks checkout first at 07:00.](docs/assets/replay.svg)

## Try a synthetic incident

**Offline** · Download **RootIQ-offline-demo** from a successful
[CI run](https://github.com/shivamgupt-a/RootIQ/actions/workflows/ci.yml),
extract the ZIP and open `RootIQ-demo.html`. At **07:00**, rewind one
second to see what the detector knew before the ranking became available.
At **11:20**, see why a brief CPU spike produced an alert without a ranking.
You can also [build the demo locally](docs/release.md#build-the-offline-demo).

**With the API** · Run from the repository root with Docker Compose v2.

```powershell
docker compose up --build --wait
```

Open the [dashboard](http://127.0.0.1:8000/) or
[API docs](http://127.0.0.1:8000/docs). This mode runs a single synthetic
shift through FastAPI without downloading RCAEval. Stop with `docker compose down`.

## What the evaluation measured

| Experiment | Result | Scope |
| --- | --- | --- |
| [RE1 service ranking](#final-test-evaluation) | 19/25 first, 25/25 top three | Known onset, five held-out scenarios |
| [RE2 service ranking](docs/re2_test.md#held-out-results) | 18/18 first | Known onset, six held-out scenarios |
| [Development replay](docs/replay.md) | Median alert delay 45 s, 8/9 ranked first | Nine previously inspected recordings |
| [Independent replay](docs/independent_replay.md) | 27/30 matched, 19/30 ranked first, median matched alert delay 55 s | Unknown onset, ten RE3-OB code-level fault scenarios |
| [Published ranking comparison](docs/published_benchmark.md) | RootIQ ranked the injected service first in 25/30 Sock Shop and 19/30 Online Boutique replays | Shared automatic alerts, N-Sigma and BARO ranking baselines |

Both known-onset tests hold out service and fault combinations **within each dataset**.
Two of the six RE2 test combinations also appear in RE1 training.
Automatic replay estimates onset from measurements with the injection schedule hidden.
These experiments do not measure live detection accuracy or prove causation.

The [alert reliability study](docs/alert_study.md) compared 12 policies
on the same nine development recordings. Grouping repeat notifications for
ten minutes reduced early notifications from 24 to 18 and total notifications
from 59 to 47. Every first-match delay and injected-service rank stayed
the same. On [30 new RE3 recordings](docs/independent_replay.md), grouping
reduced early notifications from 60 to 46 and total notifications from 176
to 124 without losing or delaying a match. The API still uses the original policy.

A separate [development cooldown study](docs/checkpoint.md#cooldown-experiment)
found that letting each service alert independently increased early alerts
from 24 to 53. No matched incident received an earlier alert or a better rank.

[Architecture](docs/architecture.md) · [Dashboard guide](docs/dashboard.md) ·
[Release checks](docs/release.md) ·
[Project checkpoint](docs/checkpoint.md)

## Run the dashboard

After [Windows setup](#windows-setup), use Node.js 22.12+ and npm from
the RootIQ directory. Build once and repeat the build after dashboard changes.

```powershell
npm.cmd --prefix dashboard ci --ignore-scripts
npm.cmd --prefix dashboard run build
```

With the [development replay](#historical-incident-replay) already generated,
start the server below. On a fresh checkout, substitute `rootiq.api:analysis_app`
for `rootiq.api:create_app` to try a synthetic CPU shift without a dataset.

```powershell
.\.venv\Scripts\python.exe -B -m uvicorn rootiq.api:create_app --factory --host 127.0.0.1 --port 8000 --no-access-log
```

Open [RootIQ](http://127.0.0.1:8000/). In recording 01, rewind from
**15:15** to **15:14** to see the difference between a confirmed alert and
a completed diagnosis. Follow [the dashboard walkthrough](docs/dashboard.md)
to inspect evidence and interpret the service map.

## Local REST API

After [Windows setup](#windows-setup), try the API without a dataset. Run
this command in PowerShell from the RootIQ directory.

```powershell
.\.venv\Scripts\python.exe -B -m uvicorn rootiq.api:analysis_app --factory --host 127.0.0.1 --port 8000 --no-access-log
```

Open [interactive API docs](http://127.0.0.1:8000/docs). Select
`POST /v1/replay`, choose **Try it out** and execute the supplied example.
The sample CPU shift raises an alert at second 270. A diagnosis follows at
second 420. Stop the server with **Ctrl+C**.

With a [generated replay](#historical-incident-replay), run the following
command to include the nine development recordings in the same API.

```powershell
.\.venv\Scripts\python.exe -B -m uvicorn rootiq.api:create_app --factory --host 127.0.0.1 --port 8000 --no-access-log
```

The [API guide](docs/api.md) includes PowerShell examples, playback clock
rules, error responses and the optional read-only container setup.

## Performance and resource use

Across nine development recordings on an Intel Core Ultra 5 125H, the
known-onset endpoint took **113 ms median** and **143 ms p95**. Automatic
replay took **529 ms median** and **1,328 ms p95**. Each endpoint handled
108 timed requests from one local client. These times measure computation
and HTTP transfer after the telemetry is available.

Run the synthetic [API benchmark](docs/performance.md) after
[Windows setup](#windows-setup). It starts its own servers and reports
latency, throughput, CPU time and peak memory.

```powershell
.\.venv\Scripts\python.exe -B scripts/run_performance.py
Start-Process ".\reports\generated\performance\index.html"
```

## Historical incident replay

After preparing the RE1 and RE2 development recordings and both scenario
splits, run these commands from RootIQ in PowerShell.

```powershell
.\.venv\Scripts\python.exe -B scripts/run_replay.py
Start-Process ".\reports\generated\replay\index.html"
```

Try recording 01 and move to **12:45**. The new alert and the diagnosis
of an earlier alert arrived at the same second. Select each event to see
which observations it used. **Restart** returns to the first sample.

Across nine development recordings, the first qualifying alert arrived
35–55 seconds after injection (median 45 seconds). The later diagnosis
ranked the injected service first in eight cases and second in one.
There were also **24 pre-injection alerts across six recordings**.
These exploratory results use known labels only for the final comparison.
The [replay guide](docs/replay.md) covers matching, alert volume,
verification and the limitations of historical playback.

<details>
<summary>Research and reproduction guide from evaluation back to data preparation</summary>

## Experiment history

RootIQ compares statistical detection and service-level Isolation Forest on all
75 RE1 Online Boutique training incidents. A frozen split keeps the five repetitions
of each service/fault scenario together. The validation stage compares detector
settings on 25 additional incidents and freezes one setting for final evaluation.
The final test evaluation covers the 25 incidents in the reserved partition.
The dependency and timing study evaluates a topology-based ranking on training data.
The [RE2 development study](docs/re2_evidence.md) checks which service calls
appear in traces and compares logs and span durations around a known injection.
The [RE2 evaluation split](docs/re2_evidence.md#frozen-scenario-split) assigns
all 90 incidents to training, validation and test by service and fault.
The [RE2 training audit](#re2-training-data) compares metric, log and trace
coverage in matched windows across the training scenarios.
The [evidence fusion study](#re2-evidence-fusion) measures how missing signals
and service names affect rankings on those same 54 training incidents.
The [temporal graph study](#re2-temporal-graph-ranking) compares observed
caller slowdowns with metric changes in the services they call.
The [RE2 validation run](#re2-validation-results) retained metrics alone.
Both eligible methods placed the injected service first in 18 of 18 validation
recordings across six scenarios. On the [separate RE2 test set](#re2-final-test-results),
metrics alone ranked the injected service first in **18 of 18 incidents**
across six other scenarios. Both experiments used the known injection time.

The first real incident has been prepared and inspected: 4,201 timestamps, 49
metric columns, and a 70-minute observation window. See the measured
[dataset audit](docs/dataset_audit.md) and its exact acquisition fallback.

For a fresh checkout, follow [Windows setup](#windows-setup) and prepare the
initial incident first. Then run the development download, split creation and
training download in that order. Each HTML report is generated locally.

## RE2 logs and traces

The three development recordings contain 464,454 log messages and 1,079,415
spans. Five of 16 reference calls match the trace names exactly. The comparison
finds nine matches if it treats `frontendservice` as `frontend`. The development
study applies this assumption only to the graph comparison. The RE1 results
below remain separate.

After preparing the initial incident and catalogue, run these commands from
the RootIQ directory in PowerShell. Existing files are verified on reruns.

```powershell
.\.venv\Scripts\python.exe -B scripts/prepare_re2_development_set.py --freeze-plan
.\scripts\download_training_set.ps1 -Partition Re2Development
.\.venv\Scripts\python.exe -B scripts/run_re2_evidence.py
```

Open `reports/generated/re2_evidence/index.html` for the comparison. The
[interpretation guide](docs/re2_evidence.md) explains missing evidence and
the difference between service latency and the injected fault location.

## RE2 scenario split

After preparing the three development incidents, run the following commands
from RootIQ to create the split and verify it offline.

```powershell
.\.venv\Scripts\python.exe -B scripts/create_re2_scenario_split.py
.\.venv\Scripts\python.exe -B scripts/create_re2_scenario_split.py --verify-only
```

| Partition | Service and fault combinations | Incidents |
| --- | ---: | ---: |
| Training | 18 | 54 |
| Validation | 6 | 18 |
| Test | 6 | 18 |

All repetitions of the three inspected scenarios stay in training. Each
partition covers all five services and all six faults. The split uses catalogue
metadata and leaves held-out telemetry unopened. Open
`reports/generated/re2_scenario_split/index.html` for the category counts
and the observation window check.

## RE2 training data

The 54 training recordings span 18 scenarios. Their 162 source files contain
77,303 metric timestamps, 8,902,707 log messages and 20,444,763 trace spans.
The coverage audit uses the three minutes immediately before and after
each known injection.

After preparing the three development incidents and freezing the RE2 split,
run these commands from the RootIQ directory in PowerShell.

```powershell
.\scripts\download_training_set.ps1 -Partition Re2Training
.\.venv\Scripts\python.exe -B scripts/prepare_re2_training_set.py --verify-only
.\.venv\Scripts\python.exe -B scripts/run_re2_training_audit.py
```

The downloader uses the 54 training assignments, reuses the three inspected
incidents and skips files already on disk. Rerun it after a transfer interruption.
The verification and audit commands work offline. Open
`reports/generated/re2_training/index.html` for the three-minute window
comparison and links to the service and metric tables.
See [RE2 training preparation](docs/re2_evidence.md#training-preparation).

## RE2 evidence fusion

With the RE2 training data prepared, run the comparison offline from RootIQ.

```powershell
.\.venv\Scripts\python.exe -B scripts/run_re2_fusion.py
```

| Training method | First | Top three | Mean reciprocal rank |
| --- | ---: | ---: | ---: |
| Metrics alone | 48/54 | 53/54 | 0.934 |
| Metrics and logs | 48/54 | 53/54 | 0.937 |
| Three sources, fixed denominator | 30/54 | 48/54 | 0.720 |
| Average of available sources | 28/54 | 42/54 | 0.664 |

The available average improved the injected service's rank in three incidents
and worsened it in 26. All three gains came from the same checkout delay
scenario. Keep metrics alone as the reference for the next experiment.
These comparisons use the known injection time and cover training only.

Open `reports/generated/re2_fusion/index.html` to inspect changed rankings,
individual score contributions and an exploratory check of frontend service
names. The [method guide](docs/re2_fusion.md) explains all nine comparisons
and walks through a currency delay. This comparison uses training data only.

## RE2 temporal graph ranking

After [RE2 training preparation](#re2-training-data), run the study offline.
It rebuilds the graph for each recording using completed trace spans.

```powershell
.\.venv\Scripts\python.exe -B scripts/run_re2_temporal_graph.py
```

| Training method | First | Top three | Mean reciprocal rank |
| --- | ---: | ---: | ---: |
| Metrics alone | 48/54 | 53/54 | 0.934 |
| Metrics with log and graph support | 46/54 | 54/54 | 0.923 |
| Same method with strict timing | 43/54 | 51/54 | 0.874 |
| Graph without logs, exploratory | 49/54 | 54/54 | 0.951 |

Requiring the callee's metric change to confirm first removed support on
133 of 146 otherwise qualifying calls across the incidents. The exploratory
result is a one-incident gain over metrics alone. This motivated the validation
comparison below. The study uses known injection times.

Open `reports/generated/re2_temporal_graph/index.html` to inspect all eight
methods and the timing checks. The [study guide](docs/re2_temporal_graph.md)
explains the scoring rules, controls and a checkout-delay example.

## RE2 validation protocol

After preparing the training data, run these commands offline from RootIQ
before downloading any RE2 holdout recordings.

```powershell
.\.venv\Scripts\python.exe -B scripts/freeze_re2_validation.py --freeze-plan
.\.venv\Scripts\python.exe -B scripts/freeze_re2_validation.py --verify-only
```

The [versioned protocol](configs/re2_validation_v1.json) fixes the scoring
code, three-minute windows and eight comparison methods. The private plan
binds those rules to 18 validation incidents across six scenarios.
Only `metrics` and `graph_no_logs` can be selected. The graph must improve
first-place hits while preserving top-three hits and mean reciprocal rank
without increasing abstentions. Otherwise metrics alone wins.

Both commands leave validation and test telemetry unopened. See the
[protocol guide](docs/re2_validation.md) for the safeguards and decision rule.

## RE2 validation results

After freezing the plan above, run these commands from RootIQ.

```powershell
.\scripts\download_training_set.ps1 -Partition Re2Validation
.\.venv\Scripts\python.exe -B scripts/run_re2_validation.py
```

| Eligible method | First | Top three | Mean reciprocal rank | Abstentions |
| --- | ---: | ---: | ---: | ---: |
| Metrics alone | 18/18 | 18/18 | 1.000 | 0 |
| Graph without logs | 18/18 | 18/18 | 1.000 | 0 |

The graph needed more first-place hits to replace metrics alone. The tie
retains **metrics alone**. These results cover six scenarios with three
repetitions each and use a known injection time. They measure retrospective
service ranking. The test results below use separate service and fault combinations.

Open `reports/generated/re2_validation/index.html` for the decision checks,
per-scenario results and all eight methods. The [validation guide](docs/re2_validation.md)
documents the blind predictions, saved selection and trace timing exception.

## RE2 final test protocol

After the validation run, freeze the final plan before acquiring any RE2 test
recordings. Use the second command to verify an existing plan offline.

```powershell
.\.venv\Scripts\python.exe -B scripts/freeze_re2_test.py --freeze-plan
.\.venv\Scripts\python.exe -B scripts/freeze_re2_test.py --verify-only
```

Both commands replay validation and verify the saved selection. Metrics alone
is both the selected method and the baseline, so the final evaluation scores
it once. The metrics-only scorer reproduced the validation scores and ranks
across 216 incident and service pairs.

The [public protocol](configs/re2_test_v1.json) fixes the scorer, windows and
evaluation rules. The [test guide](docs/re2_test.md) describes the private plan
and its safeguards. Neither command downloads or scores test recordings.

## RE2 final test results

After freezing the plan, run the following commands from RootIQ.

```powershell
.\scripts\download_training_set.ps1 -Partition Re2Test
.\.venv\Scripts\python.exe -B scripts/run_re2_test.py
```

| Method | Top-1 | Top-3 | Top-5 | MRR | Abstentions | First-place ties |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Metrics alone | 18/18 | 18/18 | 18/18 | 1.000 | 0 | 0 |

The scorer saved 217 service rankings before the evaluator joined labels.
Each of the six held-out scenarios had three repetitions. In the closest
case, a product catalogue delay, the injected service scored 0.99695 and the
frontend scored 0.99506. These scores measure relative changes and carry no
calibrated confidence estimate.

Open `reports/generated/re2_test/index.html` for the six scenario results,
closest rankings and incident evidence. The [test guide](docs/re2_test.md#held-out-results)
explains the scope and offline verification. This small, known-onset experiment
measures retrospective service localization. Live detection remains untested.

## Incident diagnoses

After the [RE2 final test run](#re2-final-test-results), generate the reports
offline from the RootIQ directory.

```powershell
.\.venv\Scripts\python.exe -B scripts/run_re2_diagnosis.py
```

Open `reports/generated/re2_diagnosis/index.html`. Start with the first
incident, which has the smallest gap between the two leading scores.
Click an evidence ID to inspect the medians, threshold and sample counts.
The JSON link provides full-precision values and source hashes.

The command verifies the existing run and checks every service rank and
score against the saved blind predictions. The diagnoses omit injection
labels. Read the [diagnosis guide](docs/diagnosis.md) for a worked example,
the interpretation limits and how to use the Python function independently.

## Verify both final evaluations offline

Once both test runs are saved locally, run the following from RootIQ.

```powershell
.\.venv\Scripts\python.exe -B scripts/verify_evaluations.py
```

This command checks the training, validation and test inputs. It recomputes
both RE1 candidates on 25 recordings and verifies all 50 saved predictions,
including the scores and alert counts. It also runs the RE2 verifier for
18 recordings and 217 service rankings. A final check across the six
registries rejects repeated IDs, identical metric files and scenario
overlap between partitions of the same dataset. It reports cross-dataset
scenario reuse separately. A missing or changed prediction stops
verification. The command leaves all records and reports untouched.

Use this check when auditing an existing run. The original RE1 report
command reuses predictions when their plan and registry hashes match.

When the local test and diagnosis reports are available, include them in
the same audit. Run this command in place of the one above.

```powershell
.\.venv\Scripts\python.exe -B scripts/verify_evaluations.py --reports
```

This also checks the six RE1 test exports, ten RE2 test exports and 38 RE2
diagnosis files against the verified scores. It renders temporary copies
under `.cache/` and reports missing, extra or changed exports. It leaves
the originals in place. The [checkpoint](docs/checkpoint.md#repeat-the-local-audit)
lists the separate automatic replay checks.

## Training comparison

Both methods learn from four minutes of each incident's own history. The harness
supplies the injection time and checks a separate minute before the fault.

| Training measure | Statistical | Isolation Forest |
| --- | ---: | ---: |
| Injected service ranked first | 53/75 | 37/75 |
| Injected service in top three | 71/75 | 63/75 |
| Mean reciprocal rank | 0.814 | 0.685 |
| Pre-injection checks with alerts | 64/75 | 67/75 |

Isolation Forest ranked the source first in 7 of 15 packet-loss incidents, compared
with 4 for the statistical detector. Both methods frequently alerted before
injection. These results describe the 15 training scenarios under fixed settings.
See the [comparison protocol](docs/scenario_split.md#training-comparison).

After preparing the development set and freezing the split, run these commands
from RootIQ. The locked environment includes scikit-learn. The first command
downloads missing training metrics and refreshes the local split audit.

```powershell
.\scripts\download_training_set.ps1
.\.venv\Scripts\python.exe -B scripts/prepare_training_set.py --verify-only
.\.venv\Scripts\python.exe -B scripts/run_training_comparison.py
```

Open `reports/generated/training_comparison/index.html` locally for results by
fault, paired scenario bootstrap intervals and links to the underlying records.

## Validation and detector selection

The selection rule and 12 candidate configurations were recorded before downloading
validation telemetry. The budget is 10 of 25 pre-injection checks with alerts.
Candidates must finish within three top-three hits of the default statistical
detector. The validation report records whether the chosen configuration met both
conditions.

The selected statistical threshold of 12 and six-bin persistence reduced
pre-injection checks with alerts from 23 to 9. Both the default and the selected
configuration ranked the injected service first in 20 of 25 validation incidents.

```powershell
.\.venv\Scripts\python.exe -B scripts/prepare_validation_set.py --freeze-plan
.\scripts\download_training_set.ps1 -Partition Validation
.\.venv\Scripts\python.exe -B scripts/run_validation_selection.py
```

Open `reports/generated/validation_selection/index.html` after the run. The
settings and selection provenance are saved under `data/private/splits/`.
See the [validation protocol](docs/scenario_split.md#validation-selection).

## Final test evaluation

After validation selection, freeze the final plan and prepare the test partition.
The evaluation uses the statistical settings chosen on validation and the original
statistical baseline. Both use the known injection time to align windows.

```powershell
.\.venv\Scripts\python.exe -B scripts/prepare_test_set.py --freeze-plan
.\scripts\download_training_set.ps1 -Partition Test
.\.venv\Scripts\python.exe -B scripts/run_test_evaluation.py
```

| Test measure | Default statistical | Selected statistical |
| --- | ---: | ---: |
| Injected service ranked first | 19/25 | 19/25 |
| Injected service in top three | 25/25 | 25/25 |
| Mean reciprocal rank | 0.880 | 0.880 |
| Pre-injection checks with alerts | 21/25 | 8/25 |
| Pre-injection bins with alerts | 152/275 | 30/275 |

These results cover five held-out service and fault combinations. Open
`reports/generated/test_evaluation/index.html` for scenario results, first-place
misses and input provenance.

## Dependency and timing study

The development graph study compares severity, earliest confirmation and
dependency timing. It uses a versioned Online Boutique reference topology and
exports the timing and source behind each supported edge.
The graph increased first-place diagnoses from 52 to 53 of 75 training incidents.
See the [dependency study](docs/dependency_study.md).

## Statistical detection and service ranking

Open `reports/generated/statistical_baseline/index.html` after running the baseline.
The detector fits past reference bins, requires persistent deviations, preserves
missingness, handles constant-reference changes separately, and exports evidence
and reusable JSON reference states. It receives telemetry only, never labels.

```powershell
.\.venv\Scripts\python.exe -B scripts/create_scenario_split.py
.\.venv\Scripts\python.exe -B scripts/run_statistical_baseline.py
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

Open `reports/generated/scenario_split/index.html` locally or read the
[protocol guide](docs/scenario_split.md). Assignments are private; public reports
contain aggregate counts. All 75 training incidents have verified blind copies.
All 25 validation incidents and 25 test incidents have verified blind copies.

```powershell
.\.venv\Scripts\python.exe -B scripts/create_scenario_split.py --verify-only
```

Reruns verify the frozen checksum and input provenance. They refuse changed seeds,
changed exposure records, or a replacement split. The development runner checks
training membership before opening incident telemetry.

## Exploratory data analysis

Open `reports/generated/eda_initial/index.html` locally.
It includes a searchable metric table, 12 figures, 9 downloadable CSV tables,
5/10/20-minute sensitivity comparisons, and moving-block uncertainty intervals.
The report describes one development incident; catalogue-wide counts are metadata
context only. No diagnostic accuracy or causal graph is inferred from this EDA.

Regenerate it without any downloads:

```powershell
.\.venv\Scripts\python.exe -B scripts/run_initial_eda.py
```

The locked environment includes plotting dependencies. For a minimal installation,
install `.[eda]` as well. See [EDA methods and interpretation](docs/eda_workflow.md).

</details>

## Windows setup

Run from this directory. Python 3.12 is the initial development interpreter.
Explicit interpreter paths avoid PowerShell activation-policy changes.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-lock.txt -r requirements-api.txt
.\.venv\Scripts\python.exe -m pip install -e ".[dev,api]" --no-deps
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m ruff check .
```

## Prepare and inspect one development incident

```powershell
.\.venv\Scripts\python.exe -B scripts/download_initial_data.py --revision 8b6c06a7a15bcecdbf70b611a13b789c5925dc17
.\.venv\Scripts\python.exe -B scripts/inspect_initial_data.py
```

Only the case index and one incident's metrics/onset file are downloaded.
The preparation script records an immutable dataset revision and SHA-256 hashes.
Reruns verify existing files instead of replacing the pinned dataset.

If the Python HTTP transport fails on Windows while native curl can reach the
host, use the explicit native transport (HTTP/1.1 with TLS 1.2 for compatibility;
certificate verification remains enabled):

```powershell
.\.venv\Scripts\python.exe -B scripts/download_initial_data.py --transport curl --revision 8b6c06a7a15bcecdbf70b611a13b789c5925dc17
```

On this machine, direct curl transfers succeeded while Python-launched HTTP
transfers were reset. The audit documents direct pinned downloads followed by
`--local-only` preparation. Once prepared, ordinary reruns need no network.

- `data/private/`: source files, labels, injection time, revision, provenance.
- `data/blind/<opaque-id>/`: metrics and label-free incident metadata. RE2
  directories also contain log fingerprints and trace spans.
- `reports/generated/initial_data_summary.json`: measured coverage and cadence.

After preparing multiple incidents, use `inspect_initial_data.py --metrics`
with the particular blind `metrics.parquet` path you want to inspect.

Private data stays in the preparation and evaluation workflow. The API accepts
metrics in memory and can load the blind replay JSON. A local Python process
inherits your account's filesystem permissions. The optional API container
mounts only that one replay file and excludes the dataset from its build.

The first incident is explicitly development-only. It must not become a held-out
test incident after its labels and telemetry have been inspected.

## Future work

Investigate why filtered N-Sigma led on Online Boutique with known onset and
why RootIQ did better on Sock Shop carts than orders in automatic replay.
Study the global cooldown on development data, including multiple failures close
together. Live ingestion would also require a policy for late or out-of-order
measurements.

## Learning task

See [the first data exercise](docs/first_data_exercise.md) and the EDA report.
Compare the number of pre-injection checks with alerts and the number of alerted
bins. Explain how a method can alert in more checks but fewer bins. The next
validation report shows how higher thresholds and longer persistence trade
pre-injection alerts against diagnostic ranking.

## Sources

- [RCAEval dataset and schema](https://huggingface.co/datasets/phamquiluan/RCAEval)
- [RCAEval paper](https://arxiv.org/abs/2412.17015)
- [Benchmark implementation](https://github.com/phamquiluan/RCAEval)

Dataset acquisition requires network access. Raw data and private labels are
excluded from Git. Preserve upstream licensing notices when redistributing data.
