# Detection reliability and alert volume

Grouping repeat notifications for ten minutes reduced early notifications
from 24 to 18 and total notifications from 59 to 47 across nine development
recordings. The [independent replay](independent_replay.md) tested that rule
on 30 additional recordings.

The API retains the original notification policy. A second failure could
affect the same metric before the grouping interval expires. The separate
[cooldown study](checkpoint.md#cooldown-experiment) examines which signals
can trigger an alert before grouping takes place.

## What changed across the nine recordings?

The [replay cohort](replay.md#measured-development-results) contains six RE1
and three RE2 training recordings. These incidents informed the alternatives
below. All twelve policies found a qualifying alert in each recording and
ranked the injected service first in eight of nine matched diagnoses. The
median diagnosis delay was 195 seconds for every policy. These are exploratory
results on one application. Unrelated events lack exhaustive labels, so early
alerts cannot establish a production false-positive rate.

| Policy | Sent | Early | Early per eligible hour | Alert median / max (s) | Root service triggered |
| --- | ---: | ---: | ---: | ---: | ---: |
| Current | 59 | 24 | 12.08 | 45 / 55 | 8/9 |
| Global 18 | 51 | 22 | 11.07 | 45 / 60 | 7/9 |
| Global 24 | 27 | 9 | 4.53 | 45 / 60 | 7/9 |
| Global 36 | 23 | 8 | 4.03 | 45 / 60 | 7/9 |
| Redis 18 | 59 | 24 | 12.08 | 45 / 55 | 8/9 |
| Redis 24 | 59 | 24 | 12.08 | 45 / 55 | 8/9 |
| Rising latency only | 53 | 22 | 11.07 | 45 / 55 | 8/9 |
| Confirm 45s | 52 | 20 | 10.26 | 60 / 70 | 8/9 |
| **Group 10m** | **47** | **18** | **9.06** | **45 / 55** | **8/9** |
| Confirm 45s + group | 42 | 16 | 8.21 | 60 / 70 | 8/9 |
| Global 24 + group | 21 | 7 | 3.52 | 45 / 60 | 7/9 |
| Rises 24 + group | 41 | 17 | 8.55 | 45 / 60 | 7/9 |

**Sent** counts notifications after grouping, including those after injection.
**Root service triggered** counts first matches whose trigger signals include
the injected service. It can differ from the later diagnosis because ranking
compares a longer time window across all services.

## Why some settings looked quieter

- **Repeated signals.** Grouping retained 47 of 59 notifications. Early
  notifications fell from 18 to 14 on RE1 and from six to four on RE2.
  All nine first-match alert times, diagnosis times and injected-service ranks
  were unchanged. The six recordings with early alerts still had at least one.
  Grouping reduces interruptions while leaving the underlying shifts in place.
- **Redis and competing triggers.** Seven early alerts included `redis_cpu`
  and five included `redis_diskio`. Raising the Redis multiplier to 24
  removed the early CPU triggers, but other metrics such as latency could
  then alert outside the shifted cooldowns. The number of early alerts stayed
  at 24. All five disk I/O triggers started from zero with a near-zero
  threshold, so doubling the multiplier had little effect on them.
- **Latency direction.** Seventeen individual downward signals appeared in
  early alerts. Ignoring falling latency removed only two early notifications
  overall. One alert can contain multiple metrics. Fast failures could also
  reduce latency, which makes a blanket filter risky.
- **Longer confirmation.** Nine bins instead of six delayed every first
  matched alert by 15 seconds. The estimated onset stayed the same in these
  recordings, so the diagnosis time did too.
- **Global 24 plus grouping.** Early volume fell by 70.8%, but recording 06
  was five seconds slower, 07 five seconds slower and 09 ten seconds slower.
  In recording 08 the injected service disappeared from the matched triggers
  while still ranking first later. Four of the seven remaining early alerts
  came from a zero reference.

### Why the quietest rule is unsafe for general use

The detector threshold is at least `multiplier × 0.05 × |reference median|`.
For a nonnegative series at baseline 10, multiplier 24 requires an absolute
change above 12. A drop from 10 to 0 changes the value by only 10. A
[synthetic regression test](../tests/test_alert_study.py) demonstrates this
blind spot. The same issue applies to multipliers of 20 or more. The final
asymmetric experiment retained multiplier 12 for falls and 24 for rises.
It detected the synthetic drop but produced 17 early notifications, only
one fewer than grouping alone. It was added after inspecting the uniform
threshold behavior.

## Experiment design

- Use the [existing detector](replay.md#how-time-and-coverage-work), with
  multiplier 12, 30 seconds of support and a 60-second global cooldown by
  default. Each variant applies its filter before checking for fresh
  transitions and applying cooldown. This lets later events emerge.
  Redis variants match the exact service name `redis`. Rising latency only
  leaves all other metric families bidirectional.
- Group after the detector emits an alert. Send a notification if at least
  one metric and direction pair has not been sent in the preceding 600
  seconds. A suppressed repeat does not extend the timer. A change of
  direction or a new metric passes immediately at this stage. Each recording
  starts with an empty history.
- Count each eligible five-second check ending at or before injection once.
  Pool the seconds across recordings before computing rates. There were
  7,155 seconds under 30-second support and 7,020 under 45-second support.
  Cooldown still counts as exposure. Gaps without eligible checks do not.
- Use the first sent alert with support entirely after or starting at
  injection and confirmation within 180 seconds. Never replace a poor
  match with a later one. Include misses, unresolved alerts and abstentions
  in the overall Top-1 denominator. Delay summaries use available matches.
  An early alert's subsequent diagnosis can overlap injection, so its
  outcome cannot label the early alert as correct or incorrect.
- [The study](../scripts/run_alert_study.py) verifies membership and checksums,
  scores every policy, checks the complete original replay against the saved
  archive and writes the blind events before joining labels. It reuses binned
  metrics and calculation results within each recording. No test or validation
  telemetry enters this comparison.

## Reproduce locally

Prepare the [development replay](replay.md#run-the-development-experiment)
first. Run from RootIQ in PowerShell.

```powershell
.\.venv\Scripts\python.exe -B scripts/run_alert_study.py
.\.venv\Scripts\python.exe -B scripts/run_alert_study.py --verify-only
Start-Process ".\reports\generated\alert_study\index.html"
```

Open **Group 10m** and **Global 24 + group** in the report to inspect
paired changes. The ignored output directory contains the offline HTML,
`summary.json` with settings and input checksums, blind `events.jsonl`,
`comparison.csv`, `cohorts.csv`, `incidents.csv` and `early_triggers.csv`.
The last file has one row per trigger metric. Group by policy, recording
and alert ID before counting notifications. Verification recomputes and
compares all seven files without replacing them.
