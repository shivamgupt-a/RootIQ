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

The next stage will prepare the 18 validation recordings under this plan,
save blind predictions, apply the rule and record the selection before any
test recordings are acquired.
