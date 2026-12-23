# RootIQ project checkpoint

**23 December 2026** · Reviewed the work through the portfolio release at
`2336725` and checked the changes below locally.

RootIQ helps an engineer decide which microservice to inspect first.
It replays recorded telemetry, detects sustained changes and ranks services
with links to the measurements behind each hypothesis. The plan covers
data quality, reproducible experiments, automatic replay, a usable API and
dashboard, release verification and an interview demonstration.

**Decision** · Keep the statistical detector, metrics-only ranking and
60-second global cooldown. The main open problem is finding more incidents
without flooding the operator with alerts. The application analyzes
recordings and submitted measurements. Live monitoring and automated
remediation remain outside the evaluated scope.

## Audit against the plan

| Area | Evidence and decision |
| --- | --- |
| Data and exploratory analysis | The [initial EDA](eda_workflow.md) examines one development incident. Catalog counts describe the available recordings. [RE2 training](re2_evidence.md) checks multimodal coverage. Keep those scopes separate. |
| Split integrity | The six RE1 and RE2 registries contain 215 distinct IDs and metric file hashes. No service and fault group crossed partitions within either dataset. Two of six RE2 test combinations also occurred in RE1 training. Exact hashes cannot detect every transformed copy. |
| Detector selection | The [training comparison](scenario_split.md#training-comparison) favored statistics over Isolation Forest, 53/75 versus 37/75 first-place hits. Both frozen statistical settings achieved 19/25 first and 25/25 top three with a known onset. The selected setting reduced one-minute pre-injection checks with alerts from 21 to 8. |
| Logs, traces and dependencies | Among [eight RE2 methods](re2_validation.md#validation-results), metrics alone tied the strongest graph variant. Keep the graph as investigation context. The [known-onset RE2 test](re2_test.md) reproduced 18/18 first across six scenarios and 217 service rankings. |
| Explanations | All 18 [diagnoses](diagnosis.md) agreed with the frozen rankings. Keep ties, abstentions and evidence links visible. The score measures a relative change and cannot establish causation. |
| Development replay | [Nine recordings](replay.md) produced 59 alerts and 55 completed diagnoses, including 19 abstentions. Four remained pending. The [12-policy study](alert_study.md) reduced notifications to 47 with ten-minute grouping. |
| Independent replay | On [30 new Online Boutique recordings](independent_replay.md), 27 matched within 180 seconds and 19 ranked the injected service first. Median delays among matches were 55 seconds to alert and 205 to diagnosis. Grouping reduced early notifications from 60 to 46, yet all 30 recordings still had an early notification. |
| Published baselines | With shared automatic alerts, [RootIQ and filtered N-Sigma](published_benchmark.md) ranked the root first in 25 vs 20 of 30 Sock Shop recordings and 19 vs 18 of 30 Online Boutique recordings. Filtered N-Sigma led 27 vs 22 on Online Boutique with known onset. N-Sigma and BARO comparisons cover ranking only. The Online Boutique recordings are reused here. |
| Serving and release | Verified both [API modes](api.md), dashboard build, playback and the offline demo locally. [Hosted CI for 2336725](https://github.com/shivamgupt-a/RootIQ/actions/runs/50521211382) passed the test and container jobs, including Chrome checks. CI uses synthetic data. Run both jobs again on the next pushed revision. |
| Performance | Reconciled 1,016 recorded latencies across ten workloads with the CSV, summary statistics and HTML report. The [benchmark](performance.md) measures the API at `a323f97`. Its 108 development replay calls had a 529 ms median and 1,328 ms p95. These are historical serial HTTP timings. |
| Portfolio | The [case study](portfolio.md) distinguishes elapsed recording time from API runtime. The local portfolio ZIP contains the project brief and standalone synthetic demo. Both matched their source files and the demo matched a fresh build. Keep private career files and recordings out of Git. |

## Corrections and verification

- The original RE1 report runner can reuse saved predictions after checking
  input hashes. Its code is part of the frozen experiment. The separate
  [verifier](../scripts/verify_evaluations.py) now supports `--reports`.
  It recomputes all 50 RE1 predictions and 217 RE2 service rows, reuses the
  RE2 tables for diagnosis and checks all **54 final exports**. All matched.
  It tolerates platform line endings and key or column ordering differences
  between initial and cached RE1 exports. Row order and values still matter.
- The API previously accepted deliberately altered archive copies with
  impossible sample counts, contradictory shifts, broken citations or
  missing alerts. [Validation](../src/rootiq/api/schemas.py) now rejects
  those inconsistencies. All nine unmodified recordings still load.
  The full replay check remains necessary to verify raw measurements.
- The previous checkpoint listed independent replay, benchmarking and
  hosted release checks as pending. The evidence above supersedes that list.
  Scoring, frozen source hashes, private records and API alert policy are
  unchanged.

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

## Priorities

1. Use synthetic overlapping incidents to test a narrower rule for
   preserving new evidence during cooldown. Measure missed signals,
   duplicate notifications, delays and ranks together. Use previously
   inspected recordings only for development. Freeze a candidate and an
   alert budget before any new independent evaluation.
2. If replay throughput becomes limiting, profile repeated diagnoses first.
   Metric evidence accounted for 71–72% of profiled replay time on two slow
   recordings. Check missing values, exact thresholds, ties and evidence
   against the frozen scorer before proposing a faster implementation.
3. For an interview, [walk through the demo](release.md#one-minute-walkthrough)
   at 06:59 and 07:00, then explain one missed alert and the cooldown result.
   A second dashboard or a more complex model would add maintenance without
   addressing this failure.

## Repeat the local audit

Run in PowerShell from RootIQ after [setup](../README.md#windows-setup)
and installing the [dashboard dependencies](../README.md#run-the-dashboard).
The demo builder refreshes the ignored synthetic HTML file.

```powershell
.\.venv\Scripts\python.exe -B -m pytest -q
.\.venv\Scripts\python.exe -B -m ruff check .
.\.venv\Scripts\python.exe -B -m ruff format --check .
npm.cmd --prefix dashboard test
node --test tests/replay_player.test.cjs
npm.cmd --prefix dashboard run build
.\.venv\Scripts\python.exe -B scripts/build_demo.py
node dashboard/tests/portable.mjs
```

The following checks require the existing private datasets, frozen records
and generated reports. They leave the saved results in place.

```powershell
.\.venv\Scripts\python.exe -B scripts/verify_evaluations.py --reports
.\.venv\Scripts\python.exe -B scripts/run_replay.py --verify-only
.\.venv\Scripts\python.exe -B scripts/run_alert_study.py --verify-only
.\.venv\Scripts\python.exe -B scripts/run_independent_replay.py --verify-only
.\.venv\Scripts\python.exe -B scripts/run_published_benchmark.py --verify-only
.\.venv\Scripts\python.exe -B scripts/study_cooldown.py
```
