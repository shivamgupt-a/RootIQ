# Evaluation audit and cooldown experiment

[Experiment guide](experiments.md) · [Replay results](independent_replay.md) · [Verification commands](#repeat-the-local-audit)

**23 December 2026** · The audit reproduced all 50 RE1 predictions,
217 RE2 service rankings and 54 final report files. A separate experiment
tested whether a service could alert while another service was in cooldown.
It more than doubled alert volume on the development set without improving
the time or rank of any match. RootIQ retains the 60-second global cooldown.

## What the audit covered

| Check | Finding |
| --- | --- |
| [Scenario isolation](scenario_split.md) | The six RE1 and RE2 registries contain 215 distinct IDs and metric file hashes. Each service and fault combination stays in one partition within its dataset. Two of the six RE2 test combinations also appear in RE1 training. |
| [RE1 detector selection](scenario_split.md#final-test-evaluation) | Both settings ranked the injected service first in 19/25 test cases. The selected setting reduced one-minute pre-injection checks with alerts from 21 to 8. |
| [RE2 ranking](re2_test.md#held-out-results) | Metrics alone tied the strongest graph variant on validation. The selected method ranked the injected service first in 18/18 test recordings across six scenarios with the start time supplied. |
| [Independent replay](independent_replay.md) | With the start time hidden, Online Boutique had 27/30 matches within 180 seconds and 19/30 first-place hits. Every recording had at least one early notification, even with ten-minute grouping. |
| [Benchmark scope](published_benchmark.md) | The ranking comparison reused the 30 Online Boutique recordings and added 30 Sock Shop recordings. Shared automatic alerts isolate the effect of changing the ranker. |
| [Performance](performance.md) | The 1,016 recorded timings across ten workloads matched the CSV, summary statistics and HTML report. The benchmark measures serial HTTP calls on revision `a323f97`. |

## Verification boundaries

The [offline verifier](../scripts/verify_evaluations.py) recomputes predictions
from blind metrics before comparing the saved records. With `--reports`, it
reuses the verified RE2 scores for diagnosis. It checks report membership,
row order and values while allowing platform line endings and differences
in RE1 column and key order. File hashes detect exact copies. They cannot
rule out all transformations of the same telemetry.

The [API archive loader](../src/rootiq/api/schemas.py) rejects impossible
sample counts, contradictory metric shifts, invalid evidence references and
missing alerts that can be inferred from signal counts. All nine development
recordings passed these checks. To verify the original readings as well,
recompute the replay from the source files.

## Cooldown experiment

The [three missed RE3 alerts](independent_replay.md#failure-analysis-after-evaluation)
followed a Redis disk I/O alert whose support window spanned injection.
The global cooldown then blocked fresh signals from the injected service.
Grouping already emitted notifications cannot recover a blocked signal.

The [development comparison](../scripts/study_cooldown.py) tested a separate
60-second clock per service. It merges alerts at the same second, retains
the original windows and thresholds and applies no notification grouping.
Both policies share rolling checks and reuse diagnoses at identical onsets.
The script verifies the global replay against the saved archive before it
joins labels. Only the original nine development recordings enter this test.

| Development measure | Global | Per service |
| --- | ---: | ---: |
| Total alerts | 59 | 124 |
| Alerts before injection | 24 | 53 |
| Early alerts per eligible hour | 12.08 | 26.67 |
| Completed diagnoses that abstained | 19 | 55 |
| Matches within 180 seconds | 9/9 | 9/9 |
| Injected service first | 8/9 | 8/9 |
| Median alert / diagnosis delay | 45 / 195 s | 45 / 195 s |

Recordings 5 and 9 account for 56 of the 65 additional alerts. Every
recording retained its original match delay and injected-service rank.
The baseline already matched all nine, so these data cannot show whether
the alternative recovers misses. Early alerts are a workload proxy over
7,155 eligible seconds. The recordings lack exhaustive labels for unrelated
events. Keep the current policy.

## Open questions

- Can the detector preserve a new service's signal during cooldown without
  sending duplicate alerts? Synthetic overlapping incidents can test this failure
  before a new evaluation on unseen data. Define an alert budget before
  selecting a candidate.
- Can repeated diagnoses share more computation? Metric evidence accounted
  for 71–72% of profiled replay time on two slow recordings. Any faster
  implementation needs to preserve threshold boundaries, missing values,
  ties and the reported evidence.

## Repeat the local audit

For synthetic tests, see [development setup](README.md#run-the-tests).
For release verification, see [GitHub Actions](release.md#github-actions).
The commands below require the private data and generated reports from
the [experiment guide](experiments.md). Run from the repository root in
PowerShell. These checks leave the saved results in place.

```powershell
.\.venv\Scripts\python.exe -B scripts/verify_evaluations.py --reports
.\.venv\Scripts\python.exe -B scripts/run_replay.py --verify-only
.\.venv\Scripts\python.exe -B scripts/run_alert_study.py --verify-only
.\.venv\Scripts\python.exe -B scripts/run_independent_replay.py --verify-only
.\.venv\Scripts\python.exe -B scripts/run_published_benchmark.py --verify-only
.\.venv\Scripts\python.exe -B scripts/study_cooldown.py
```
