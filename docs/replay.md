# Historical incident replay

An alert marks a sustained metric change. A diagnosis needs enough
follow-up measurements to rank candidate services. Replay preserves
both timestamps so the dashboard can show exactly which evidence was
available at each point in the recording.

![Synthetic checkout CPU change at 04:00, alert at 04:30 and diagnosis at 07:00](assets/replay.svg)

## Run the development experiment

Prepare the [six RE1 development recordings](experiments.md#re1-development-and-split), the [RE2 development cohort](re2_evidence.md)
and both [RE1](scenario_split.md) and [RE2](re2_evidence.md#frozen-scenario-split)
scenario splits. All nine recordings belong to training groups. Run from
RootIQ with the project environment installed.

```powershell
.\.venv\Scripts\python.exe -B scripts/run_replay.py
Start-Process ".\reports\generated\replay\index.html"
.\.venv\Scripts\python.exe -B scripts/run_replay.py --verify-only
```

The first command generates three local files in `reports/generated/replay/`.
The verification command recomputes the results and compares all three files
byte for byte. It stops on a missing or changed file and leaves it untouched.

| File | What it contains |
| --- | --- |
| `index.html` | Offline player with an elapsed clock, event history, trigger measurements and later rankings |
| `replay.json` | All blind events, checks, detector settings and input hashes |
| `evaluation.json` | Separate development comparison with the injection schedule, delays and root ranks |

The player starts at the first alert when one exists. Choose **Restart** to
see the initial reference period. **Next event** advances one event, including
two events at the same second. **Next diagnosis** skips ahead to the next
available explanation. When none remain, playback moves to the end. The plot
rescales to the largest number of confirmed metrics seen so far. Rewinding
hides later results. The HTML contains the full blind run for offline use.

## Follow recording 01

At **12:45** select alert A003. RootIQ has observed six consecutive shifts in
checkout service CPU and estimates their start at **12:15**. A002 also gets
its diagnosis at **12:45**. Its evidence belongs to the earlier alert.
The A002 diagnosis abstains. At **15:15**, A003 has its own diagnosis,
which ranks `checkoutservice` first. Compare the triggering measurement
with the strongest metric in the service ranking.

## How time and coverage work

1. The [runner](../scripts/run_replay.py) verifies development membership,
   source bindings and blind checksums. The [engine](../src/rootiq/replay.py)
   receives an opaque ID and a metrics frame. It has no injection schedule,
   service labels, fault labels or access to the private catalogue.
2. The first measurement sets time zero. The engine expects sorted, unique,
   timezone-aware one-second timestamps with optional gaps. Each five-second
   bin includes its left boundary and excludes its right boundary. At least
   four observed values are needed for a metric's bin median. No interpolation
   is used.
3. Every completed check compares the latest six bins with the preceding
   48 bins (four minutes). The candidate run is excluded from the reference.
   At least 24 reference medians and all six candidate medians must exist.
   An empty bin interrupts a run. A missing check supplies no evidence of
   normal operation. The first possible alert is at 04:30.
4. The reference center is the median. Noise uses 1.4826 times the median
   absolute deviation, with interquartile range divided by 1.349 and then
   sample standard deviation as fallbacks. The threshold is 12 times the
   largest of noise, 5% of the absolute center and a roundoff tolerance.
   All six medians must exceed that distance on the same side of the center.
   The threshold multiplier and persistence come from the RE1 selection.
   The relative floor comes from RE2. Their combination with a rolling
   reference is a new development rule.
5. A new sustained shift raises an alert. Simultaneous triggers share an
   alert ID. One continuous shift produces a single trigger. A 60-second
   cooldown across all services suppresses new triggers during that minute
   and can hide a separate fault. The checks still count confirmed metrics.
6. The estimated onset is 30 seconds before confirmation. The
   [diagnosis method](diagnosis.md) compares 180 seconds on either side of
   that estimate. A ranking can first appear 150 seconds after the alert.
   If a sample is missing at the closing boundary, the engine waits for the
   next recorded timestamp to confirm coverage. It excludes that boundary
   value from the score. A recording can end with an unresolved alert.

The engine processes batches of up to 64 checks using time offsets that end
at each individual check. With a timezone-aware cutoff, it discards later
rows before validating measurement values or computing medians. For example,
this call returns only evidence available after five minutes.

```python
from rootiq.replay import replay
import pandas as pd


def first_five_minutes(incident_id, metrics):
    clock = metrics.index[0] + pd.Timedelta(minutes=5)
    return replay(incident_id, metrics, cutoff=clock)
```

## Measured development results

After replaying every recording, the evaluator matches the **first** alert
whose six supporting bins start at or after injection and whose confirmation
is within 180 seconds of injection. Delays use confirmation time. An alert
at the injection boundary used only earlier measurements and counts as early.
An alert spanning injection is counted separately. Later diagnoses cannot
replace a poor first match.

| Recordings | Alerts | Diagnoses ready | Early alerts | Matched recordings | First-place diagnoses |
| --- | ---: | ---: | ---: | ---: | ---: |
| RE1 (6) | 44 | 41 | 18 | 6 | 5 |
| RE2 (3) | 15 | 14 | 6 | 3 | 3 |
| Total | 59 | 55 | 24 | 9 | 8 |

Matched alerts arrived 35–55 seconds after injection (median 45 seconds).
Matched diagnoses arrived 185–205 seconds after injection (median 195 seconds).
The injected service ranked second on the RE1 currency service loss recording.
Of the 55 completed analyses, 36 ranked a service and 19 abstained.
Four late alerts had insufficient follow-up time. Six recordings had early
alerts. Among the 24 early alerts, seven included `redis_cpu` and five
included `redis_diskio`. Several metrics can trigger the same alert.
An early alert indicates a pre-injection deviation. The dataset
does not label every unrelated event, so the count cannot establish a
production false-positive rate.

The replay command also reports **12.08 early alerts per eligible hour**
across the nine recordings. The 24 alerts occurred during 7,155 eligible
seconds. Each completed five-second check ending at or before injection
counts once if at least one metric had enough data. This excludes warm-up
and gaps without eligible checks. Cooldown periods still count toward
exposure. Pool the seconds before dividing because the recordings differ
in length. The rate is unavailable when there are no eligible checks.
The calculation runs after scoring and leaves the saved files unchanged.

The [alert reliability study](alert_study.md) replays this cohort under 12
policies and compares the effects of stricter thresholds, longer confirmation
and grouping repeated notifications. Its output is separate from this archive.

These nine previously inspected examples helped develop the rule. They
provide no held-out estimate of detection accuracy. Playback uses recorded
event time and assumes ordered measurements. It does not test ingestion
delays, live traffic or the effect of out-of-order arrivals.

## Regression checks

Run the Python tests and, if Node.js is installed, the optional player tests.
The player tests simulate time and controls without browser dependencies.

```powershell
.\.venv\Scripts\python.exe -B -m pytest -q tests/test_replay.py
node --test tests/replay_player.test.cjs
```
