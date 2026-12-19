# RE2 final test protocol v1

The final question is how often RootIQ ranks the injected service first
across 18 reserved Online Boutique incidents. These cover six service and
fault combinations with three repetitions each. They are disjoint from the
training and validation scenarios. The [held-out results](#held-out-results)
cover the fixed method selected by validation.

## Freeze and verify

Complete the [validation run](re2_validation.md#reproduce-the-selection)
first. From RootIQ in PowerShell, run the first command before acquiring
test recordings. Use the second command for later checks.

```powershell
.\.venv\Scripts\python.exe -B scripts/freeze_re2_test.py --freeze-plan
.\.venv\Scripts\python.exe -B scripts/freeze_re2_test.py --verify-only
```

Both commands run offline. The [freeze script](../scripts/freeze_re2_test.py)
reconstructs the split from pinned catalogue metadata, verifies training and
validation files, replays the eight validation methods and checks the saved
predictions and selection. It requires the original validation records.

| Record | What it fixes |
| --- | --- |
| [Public test protocol](../configs/re2_test_v1.json) | Pinned revision, catalogue and split, method, windows, evaluation rules and source hashes |
| [Public validation protocol](../configs/re2_validation_v1.json) | Earlier scoring code, selection rules and dependency lock, linked by SHA-256 |
| `data/private/splits/re2_test_plan_v1.json` | Exact test roster, selected method and hashes of both the public test protocol and local validation records |

The private plan is ignored by Git. Its hash depends on the checkout's opaque
incident IDs. Initial creation checks for existing test directories, ID maps,
registries, predictions and results before and after validation replay. This
check covers the project's known paths. It cannot detect use of an external
copy of the dataset. Verification uses the existing plan and never opens
test telemetry. If it fails, preserve the records and compare the reported
input with the reviewed version before proceeding.

## One method and one input

Validation retained `metrics`, which is already the reference method.
Report it once. The [test scorer](../src/rootiq/evaluation/re2_test.py)
uses the same window, metric evidence and ranking functions as validation.
The final test requires only `metrics.parquet` from each assigned incident.

The replay compared all 216 combinations of 18 validation incidents and 12
services with metric columns. Every observed score, rank and signal count
matched exactly. A thirteenth name in the multimodal inventory had no metric
score or rank. The replay rejects any change to a scored row, even when the
winning service stays the same.

## Evaluation rules

1. Use the known injection time as the boundary. Compare the preceding 180
   seconds with the following 180 seconds. Include each start and exclude
   each end. A metric needs at least 120 samples per window.
2. Use each service's strongest eligible metric change with the frozen
   thresholds. Preserve unavailable scores. Only positive scores receive
   ranks, and ties take the last occupied position.
3. Save all blind predictions before joining labels. Check each opaque ID
   against its metric service inventory. Reject extra methods, duplicate or
   missing pairs, inconsistent ranks and unexpected fields.
4. Report **Top-1 hits out of 18** as the primary result. Also report Top-3,
   Top-5, mean reciprocal rank, abstentions and first-place ties. An unranked
   or absent injected service earns zero credit. No positive score means
   abstention. Every incident stays in the denominator.
5. Include per-incident and per-scenario tables. The three repetitions of a
   scenario can be related. Interpret the result as retrospective service
   localization with a known onset. This experiment does not measure online
   detection, identify the fault type or establish production accuracy.

## Run and verify

After the freeze, use PowerShell from RootIQ.

```powershell
.\scripts\download_training_set.ps1 -Partition Re2Test
.\.venv\Scripts\python.exe -B scripts/run_re2_test.py
```

The downloader requests one metrics file for each of the 18 verified test
assignments at the pinned dataset revision. It skips cached files. The
[preparation script](../scripts/prepare_re2_test_set.py) rejects duplicate
source hashes and reused training or validation IDs. It checks dimensions,
timestamps and pre-injection row counts against the catalogue, then checks
each blind export against its source. The registry covers 18 raw metric
files, 18 blind exports and 18 incident manifests.

The [runner](../scripts/run_re2_test.py) gives the scorer opaque IDs, known
onsets and blind file hashes. It validates every incident and service pair,
saves the complete batch, then reads it back for the frozen evaluator.
The following local records are excluded from Git.

| Path under `data/private/` | Contents |
| --- | --- |
| `re2_test_ids.json` | Mapping from source names to opaque IDs |
| `re2_test_set.json` | Test roster, registered files and hashes |
| `splits/re2_test_predictions_v1.json` | Blind rankings and input hashes |
| `splits/re2_test_results_v1.json` | Incident, scenario and overall results with the prediction hash |

To verify the existing records offline without regenerating the report, run

```powershell
.\.venv\Scripts\python.exe -B scripts/run_re2_test.py --verify-only
```

Reruns check the original records without overwriting them. Preserve the
records if a mismatch occurs. Independent checkouts generate different
opaque IDs. Compare aggregate and scenario results across checkouts.

## Held-out results

Metrics alone ranked the injected service first in **18 of 18 incidents**.
Top-3 and Top-5 were also 18/18. Mean reciprocal rank was 1.000 with zero
abstentions and zero first-place ties.

| Injected service | Fault | Top-1 | Strongest metric on the injected service in all three runs |
| --- | --- | ---: | --- |
| checkoutservice | socket | 3/3 | CPU |
| currencyservice | cpu | 3/3 | Median latency |
| emailservice | disk | 3/3 | Disk I/O |
| emailservice | mem | 3/3 | 90th percentile latency |
| productcatalogservice | delay | 3/3 | 90th percentile latency |
| recommendationservice | loss | 3/3 | 90th percentile latency |

The metric inventory contained 12 service names in 17 recordings and 13
in one, producing 217 rows. Seventeen incidents had at least two positive
scores. There were no first-place misses to investigate. As a descriptive
check after evaluation, the three smallest gaps between the leading two
scores all occurred during product catalogue delays. In repetition two,
`productcatalogservice_latency-90` scored 0.996952 and `frontend_latency-50`
scored 0.995063. The 0.001890 gap was computed before rounding and carries
no calibrated confidence interpretation.

Use `reports/generated/re2_test/index.html` to inspect these cases. Follow
the opaque ID from `score_gaps.csv` to `metric_evidence.csv` to compare
medians, reference scales and thresholds. The gap analysis has no effect
on the frozen decisions. The report includes separate CSV tables for
rankings, service evidence, first-place misses, incident results, scenario
results and overall results, plus a JSON summary.

These results cover one application and six combinations held out within
RE2. Two also appeared in RE1 training, currency service CPU and product
catalogue delay. All 215 metric files across the two studies have distinct
checksums. Repeated scenarios limit the evidence
for generalization. For example, CPU was the strongest signal for the
checkout socket fault. Finding the right service leaves the failure mechanism
open for investigation. Future method changes need fresh evaluation data.
