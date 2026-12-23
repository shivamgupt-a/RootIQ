# Ranking services with incomplete evidence

Does adding logs and traces help locate the injected service? This first RE2
study compares eight combinations using the recorded names, then tests one
name change separately. The experiment covers 54 training recordings from 18
service and fault combinations. Each combination has three repetitions.

## Reproduce the experiment

Complete the [training preparation](experiments.md#re2-training-data) once.
From RootIQ, run the following command offline.

```powershell
.\.venv\Scripts\python.exe -B scripts/run_re2_fusion.py
```

The script verifies the frozen split, training registry and all 378 registered
files. It reads one blind incident at a time and rechecks its telemetry hashes.
The evaluator supplies the known injection time to form two adjacent three-minute
windows. Both windows include their start and exclude their end. Spans must
start inside a window and finish by its end. The scoring functions receive the
window contents. They never receive the injected service, fault or source case.
The evaluator attaches labels after generating all rankings.

## How the scores work

These rules describe changes between equal windows. Scores range from zero
to one. They have no probability calibration. The thresholds in
[`FusionConfig`](../src/rootiq/ranking/fusion.py) are initial training heuristics.
The earlier RE1 detector and its frozen settings remain unchanged.

| Source | Required in each window | Evidence |
| --- | --- | --- |
| Metrics | 120 readings per metric | Largest qualifying shift in a service's metric medians |
| Logs | 30 messages per service | Larger of the change in volume and the change in template shares |
| Traces | 30 completed spans per service | Larger of the rise in p95 duration and the rise in the known error rate |

**Metrics.** Estimate variation in the before window using scaled median
absolute deviation, then interquartile range or standard deviation when
needed. A constant reference has zero estimated variation. Set the threshold
to three times the larger of that variation and 5% of the absolute reference
median. An absolute median shift at or below the threshold scores zero.
Otherwise the score is `1 − threshold / shift`. A change away from a constant
zero reference therefore scores one. Inspect these cases in `metric_evidence.csv`.
This rule can miss brief spikes and gives services with many metrics more
opportunities for a large score.

**Logs.** Compare volume using `1 − smaller count / larger count`. For each
service, pool templates occurring fewer than five times across the two windows
into one bucket. Compute total variation as half the sum of the absolute
differences in template shares, including that bucket. Pooling limits the
impact of unique message fingerprints. The larger change scores zero up to
0.20. Above that point, subtract 0.20 and divide by 0.80.

**Traces.** For an increase in p95 span duration, compute `1 − before / after`
and apply the same 0.20 cutoff and rescaling. Flat or falling latency scores
zero. The error signal uses the positive difference between the two fractions
of nonzero statuses, with at least 30 known statuses per window. Missing codes
contribute to neither count. Duration can still contribute when status is
unknown. The trace score takes the larger available signal.

**Combining evidence.** A missing or undersampled source stays blank. Enough
observations with no qualifying change give a measured zero. The available
average divides the sum by the number of usable sources, including measured
zeros. The fixed comparison always divides by three. For example, a metric
score of 0.9, missing logs and a trace score of zero give 0.45 with the
available average and 0.30 with the fixed denominator. A service with no
usable evidence has no score under either rule.

Only positive scores receive ranks. If two services tie for first, both
receive rank two for evaluation. If no score is positive, the method abstains.
Missing and unsupported roots receive zero reciprocal rank and no top-k hit.
All 54 incidents remain in every denominator.

## Training results

| Sources | First | Top three | Top five | Mean reciprocal rank | Abstentions |
| --- | ---: | ---: | ---: | ---: | ---: |
| Metrics | 48 | 53 | 54 | 0.934 | 0 |
| Logs | 1 | 4 | 5 | 0.041 | 38 |
| Traces | 28 | 29 | 34 | 0.548 | 0 |
| Metrics and logs | 48 | 53 | 54 | 0.937 | 0 |
| Metrics and traces | 27 | 34 | 42 | 0.630 | 0 |
| Logs and traces | 25 | 29 | 31 | 0.512 | 0 |
| All three, fixed denominator | 30 | 48 | 50 | 0.720 | 0 |
| All three, available average | 28 | 42 | 45 | 0.664 | 0 |

The pair comparisons also average available sources. Across 702 service and
incident pairs, 646 had comparable metrics, 481 had enough logs and 377 had
enough spans. Averaging available evidence gave a service with only one
usable source first place 19 times. All 19 missed the injected service.
The trace-only name `frontendservice` accounted for 18 of these misses.

After inspecting these errors, we tried a separate sensitivity check. Mapping
`frontendservice` spans to `frontend` before aggregation gave 29 first-place,
43 top-three and 51 top-five hits, with mean reciprocal rank 0.681.
This exploratory assumption leaves the eight primary comparisons unchanged.

### Why a caller can outrank the injected service

In the first currency delay repetition, the service's p95 span duration fell
from 0.258 to 0.252 ms. At the same time, the p95 recorded under
`frontendservice` rose from 66.740 to 443.935 ms.

| Recorded name | Metric score | Log score | Trace score | Available average |
| --- | ---: | ---: | ---: | ---: |
| currencyservice | 0.994 | 0 | 0 | 0.331 |
| checkoutservice | 0.967 | 0 | 0.782 | 0.583 |
| frontendservice | Missing | Missing | 0.812 | 0.812 |

The metric signal pointed to currency. The average diluted that signal while
the frontend trace retained its entire score. A caller can spend time waiting
on another service. A long span alone cannot identify where the wait began.

Overall, the available average improved the root's rank in three incidents,
worsened it in 26 and left it unchanged in 25. All three gains occurred in
checkout delay. The small difference between metrics and metrics plus logs
also needs independent evaluation. Keep metrics alone as the benchmark.
The [temporal graph experiment](re2_temporal_graph.md) tests whether observed
calls help distinguish caller symptoms from evidence at the callee. Keep validation
and test telemetry reserved until the comparison and selection rules are frozen.

## Inspect the output

Open `reports/generated/re2_fusion/index.html` and expand the changed rankings.
Choose an incident ID and follow it through the tables below.

| File | What to inspect |
| --- | --- |
| `rankings.csv` | Blind service ranks, source contributions, usable signal count and total score by method |
| `service_evidence.csv` | Exact-name scores and underlying log and span statistics |
| `metric_evidence.csv` | Metric medians, sample counts, reference scale, threshold and score |
| `alias_evidence.csv` | Evidence for the separate `available_alias` comparison |
| `incident_results.csv` | Injected service, candidates, ties, rank and reciprocal rank change from metrics |
| `scenario_results.csv` | Results grouped by injected service, fault and method |
| `comparison.csv` | Overall results for all nine comparisons |
| `summary.json` | Thresholds, source combinations, coverage, revision and input hashes |

The generated tables and private recordings remain local. These results
describe known-onset training incidents. Detecting an unknown onset and
measuring performance on unseen scenarios are separate tasks.
