# RE2 validation protocol v1

The question is whether adding evidence from recorded calls improves service
ranking over metrics alone. In [training](re2_temporal_graph.md), the graph
without logs placed the injected service first 49 times in 54 incidents.
Metrics alone did so 48 times. We explored the graph variant after seeing
other training results. This one-incident difference motivated a separate
validation experiment.

## What is frozen

The [public protocol](../configs/re2_validation_v1.json) records the pinned
dataset revision, catalogue and split hashes, scoring parameters, candidate
roles, evaluation rules and hashes of 21 source and dependency files.
Git tracks this protocol. The local plan at
`data/private/splits/re2_validation_plan_v1.json` records the protocol hash,
training registry hash and exact validation assignments. Git ignores the
private plan and all telemetry.

| Partition | Service and fault combinations | Recordings | Purpose |
| --- | ---: | ---: | --- |
| Training | 18 | 54 | Develop methods and check their assumptions |
| Validation | 6 | 18 | Apply one fixed selection rule |
| Test | 6 | 18 | Evaluate the selected method and baseline after selection |

Each combination has three repetitions. The same combination cannot appear
in more than one partition. All partitions contain the same five services
and six fault types. Report both per-incident and per-scenario results.
Only six distinct scenario groups are available for validation, and
repetitions within a group can be related.

## Run the offline checks

After [training preparation](../README.md#re2-training-data), use PowerShell
from RootIQ. The first command must precede RE2 holdout acquisition.

```powershell
.\.venv\Scripts\python.exe -B scripts/freeze_re2_validation.py --freeze-plan
.\.venv\Scripts\python.exe -B scripts/freeze_re2_validation.py --verify-only
```

The commands reconstruct the split from metadata, check the public protocol
against the implementation and verify the training registry and its 378 files.
First creation stops if any reserved incident directory or RE2 holdout ID
mapping or registry already exists. Later runs verify the existing plan
without rewriting it. Neither command downloads data or selects a winner.

The checks detect changes to the registered inputs and known local acquisition
paths. They cannot establish whether someone examined another copy elsewhere.
If verification fails, compare the inputs with their reviewed Git versions.
Preserve the original plan when investigating a mismatch.

## Which methods can win

- **Baseline** — `metrics` uses the strongest qualifying metric shift.
- **Challenger** — `graph_no_logs` adds bounded support from a slowdown
  on an observed call. Both the metric shift and slowdown must persist.
  Either can confirm first. Log scores have no effect on this candidate.
- **Comparison only** — `metrics_logs`, `available`, `local`, `graph`,
  `temporal_graph` and `temporal_no_logs` provide context. Their results
  cannot change the selection.

All eight methods use the [training scorer](../scripts/run_re2_temporal_graph.py)
with the same parameters. Compare 180 seconds immediately before injection
with 180 seconds starting at injection. Include each interval's start and
exclude its end. Each span must finish by the end of its interval. Build calls
within each window using exact recorded names. The known onset and full
windows make this a retrospective diagnosis experiment.

## Decision rule

Verify the frozen plan before acquiring or scoring validation data. Keep
labels separate until blind rankings for all methods and incidents have
been produced. The [evaluation code](../src/rootiq/evaluation/re2_validation.py)
checks the assignment metadata, paired candidate rows, scores and ranks.
Duplicate, missing or inconsistent pairs stop evaluation.

The graph replaces metrics alone only when **every** condition holds across
the same 18 validation incidents.

| Measure | Requirement for the graph |
| --- | --- |
| Top-1 hits | Strictly more |
| Top-3 hits | At least as many |
| Mean reciprocal rank (MRR) | At least as high, compared before rounding |
| Abstentions | No more |

For example, gaining one first-place hit while losing a top-three hit
retains the baseline. A tie on first-place hits also retains the baseline.
Top-five hits and ties are reported separately.

Only positive scores receive ranks. Two services tied for first both receive
rank two. A missing or unranked injected service contributes zero to all hit
counts and reciprocal rank. A method abstains when no service has a positive
score. Every incident stays in the denominator.

## Reproduce the selection

After the offline checks above, use PowerShell from RootIQ.

```powershell
.\scripts\download_training_set.ps1 -Partition Re2Validation
.\.venv\Scripts\python.exe -B scripts/prepare_re2_validation_set.py --verify-only
.\.venv\Scripts\python.exe -B scripts/run_re2_validation.py
```

The downloader requests metrics, logs and traces for the 18 validation
assignments only. It skips cached files. Preparation checks for duplicate
sources within validation and against training, assigns opaque incident IDs
and verifies each blind export against its source. The registry at
`data/private/re2_validation_set.json` covers 54 source files, 54 blind
exports and 18 blind incident manifests.

The runner passes blind telemetry and known injection times to the frozen
scorer. It saves 1,872 service scores covering 18 recordings, 13 observed
service names per recording and eight methods. The evaluator reads this
batch back before joining the injected service and fault. The two local
records below are created once under `data/private/splits/`.

| File | Contents |
| --- | --- |
| `re2_validation_predictions_v1.json` | Blind scores, ranks, contributions and input hashes |
| `selected_re2_method_v1.json` | Selected method, four decision checks, aggregate and scenario results and prediction hash |

Reruns recompute the scores and verify the existing records byte for byte.
The HTML report, seven CSV tables and JSON summary are regenerated under
`reports/generated/re2_validation/`. Git ignores these outputs and private
records. A new checkout assigns new opaque IDs, so compare aggregate scores
across checkouts and file hashes within the original checkout.

### Trace timing exception

During preparation, the second checkout memory recording had 327,148 spans.
Of these, 42,510 started after the last metric second. The first late start
was 284.000221 seconds after injection, beyond the 180-second scoring window.
The training exporter would reject this recording. Before scoring, we added
a validation-only check for the exact trace file with SHA-256
`e126fdd6b5d0bb5d8cb83aa0658234bdf047eabcc3c045ff0fc99078f2b1f408`.
It requires the expected late count, no early starts and full metric coverage
through the scoring window. Other files retain the original bounds checks.

All rows were preserved. Scoring this recording with and without the late
spans produced identical service, metric and edge evidence and the same 104
ranking rows. The frozen scorer, time windows and selection rule stayed unchanged.

## Validation results

| Method | First | Top three | Top five | MRR | Eligible |
| --- | ---: | ---: | ---: | ---: | --- |
| `metrics` | 18 | 18 | 18 | 1.0000 | Yes |
| `graph_no_logs` | 18 | 18 | 18 | 1.0000 | Yes |
| `metrics_logs` | 16 | 18 | 18 | 0.9444 | No |
| `available` | 5 | 13 | 18 | 0.5481 | No |
| `local` | 17 | 18 | 18 | 0.9722 | No |
| `graph` | 17 | 18 | 18 | 0.9722 | No |
| `temporal_graph` | 16 | 18 | 18 | 0.9444 | No |
| `temporal_no_logs` | 17 | 18 | 18 | 0.9722 | No |

**Selected method — `metrics`.** Neither eligible method missed a first-place
hit, so the graph could not satisfy the strict improvement requirement.
All eight methods had zero abstentions and zero ties for first within
individual rankings.

Both eligible methods scored 3/3 first-place hits in each scenario.

| Injected service | Fault | Strongest metric for the injected service across three runs |
| --- | --- | --- |
| checkoutservice | mem | Memory twice, CPU once |
| currencyservice | disk | Disk I/O twice, 90th percentile latency once |
| currencyservice | socket | 50th percentile latency twice, socket once |
| emailservice | loss | 90th percentile latency three times |
| productcatalogservice | cpu | 90th percentile latency three times |
| recommendationservice | delay | 90th percentile latency three times |

For example, latency was the strongest signal in all three product catalogue
CPU incidents. Correctly locating a service does not identify its fault type.
The metric rule assigned positive scores to multiple services in 16 of 18
recordings. The graph contributed to at least one service in 15 recordings
without changing which service ranked first.

These six scenarios provide limited evidence about generalization. The next
step is to freeze the RE2 test protocol with the selection recorded above
before acquiring the 18 reserved test recordings.
