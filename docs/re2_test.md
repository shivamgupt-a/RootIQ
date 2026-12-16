# RE2 final test protocol v1

The final question is how often RootIQ ranks the injected service first
across 18 reserved Online Boutique incidents. These cover six service and
fault combinations with three repetitions each. They are disjoint from the
training and validation scenarios. Test performance remains unknown until
the evaluation runs.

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

The next phase will acquire the assigned test metrics, persist the blind
batch and apply these rules once. Keep method selection closed.
