# Independent replay on RE3 Online Boutique

**Ten-minute grouping passed the frozen comparison.** It withheld 52 of 176
notifications, including 14 before injection. All 30 recordings retained
the same match status, matched alert time, diagnosis time and injected
service rank. The API continues to use the original policy.

## What an independent test means here

We selected the entire RE3-OB cohort from the pinned RCAEval catalog before
downloading its telemetry. These are 30 code-level fault recordings from the
same application as the earlier work. They cover ten service and fault
combinations with three repetitions each. This tests transfer to different
faults within Online Boutique. It does not measure cross-application performance,
production false-positive rates or live ingestion.

The [public protocol](../configs/re3_replay_v1.json) fixes the catalog,
source hashes, current statistical detector, metric scorer, notification rules
and decision criteria. The [runner](../scripts/run_independent_replay.py)
checks the six earlier registries, excludes prior IDs and metric file hashes,
and rejects duplicate RE3 files. All 30 recordings passed the one-second
cadence, shape and boundary checks. All metric columns were recognized.
No log or trace inputs were used.

## Results

| Measure | Current | Group 10m |
| --- | ---: | ---: |
| Notifications sent | 176 | 124 |
| Before injection | 60 | 46 |
| Eligible seconds before injection | 13,650 | 13,650 |
| Early notifications per eligible hour | 15.82 | 12.13 |
| Recordings with an early notification | 30 | 30 |
| Matched within 180 seconds | 27/30 | 27/30 |
| Missed | 3 | 3 |
| Median / maximum matched alert delay | 55 / 160 s | 55 / 160 s |
| Median matched diagnosis delay | 205 s | 205 s |
| Injected service among initial triggers | 19/30 | 19/30 |
| Injected service ranked first | 19/30 | 19/30 |
| Abstentions among matched diagnoses | 1 | 1 |
| Abstentions across all notifications | 60 | 43 |
| Pending at end across all notifications | 19 | 12 |

The primary paired decision required **fewer early notifications, zero lost
matches, zero delayed matches and zero losses of first place**. Grouping
removed one early notification in each of 14 recordings and none in the other
16. Twelve of those 14 involved Redis disk I/O. Both policies still sent
at least one early notification in every recording. Repeated incidents within
ten minutes could be hidden by grouping and need separate testing.

### How to interpret these numbers

- Detection sees metrics and an opaque ID. After the 60-second global
  cooldown, the candidate sends an alert only if some metric and direction
  pair has not been sent in the preceding 600 seconds. Each recording starts
  with an empty history. Suppression does not extend that timer.
- The complete blind event batch, including empty timelines, both sets of
  notification IDs and all service rankings, is saved before the evaluation
  joins the private injection schedule. This is logical separation within
  one local process.
- Match the first sent alert with all 30 seconds of support at or after
  injection and confirmation within 180 seconds. A temporal match alone
  cannot identify the cause. Delays use available matches. Top 1 includes
  all 30 recordings, including misses and abstentions. Equal scores receive
  the last rank occupied by the tie.
- Each eligible five-second check ending at or before injection contributes
  five seconds once, regardless of how many metrics qualify. Warm-up and
  missing checks are excluded. Cooldown is part of exposure. The 3.79 hours
  of exposure are pooled across recordings.

## Failure analysis after evaluation

| Injected service and fault | Matches | Ranked first |
| --- | ---: | ---: |
| Ad F3 | 2/3 | 2/3 |
| Ad F4 | 2/3 | 2/3 |
| Ad F5 | 3/3 | 3/3 |
| Cart F1 | 3/3 | 0/3 |
| Currency F1 | 3/3 | 0/3 |
| Email F1 | 3/3 | 3/3 |
| Email F2 | 3/3 | 3/3 |
| Email F3 | 3/3 | 3/3 |
| Email F4 | 2/3 | 2/3 |
| Email F5 | 3/3 | 1/3 |

The [miss audit](../scripts/audit_replay_misses.py) traces the unmodified
detector's intermediate signals. In all three misses, `redis_diskio` triggered
an alert with a support window spanning injection. These alerts did not
qualify as matches. They did start the global cooldown. New signals from
the injected service then arrived during cooldown.

| Miss | Redis alert after injection | First blocked signal |
| --- | ---: | --- |
| Email F4, repetition 1 | 10 s | CPU, memory and socket at 50 s |
| Ad F3, repetition 1 | 15 s | Error at 45 s |
| Ad F4, repetition 3 | 20 s | CPU, memory and socket at 50 s |

The notification grouping layer runs **after** cooldown, so it cannot recover
these alerts. Separately, all six Cart F1 and Currency F1 recordings matched
in time, but frontend or external frontend led their rankings. One Email F5
match abstained. A descriptive post-run count places the injected service
in the top three in 25/30 recordings. None of these observations were used
to change the scoring rule.

The [development cooldown experiment](checkpoint.md#cooldown-experiment)
tested separate service clocks on nine training recordings. A future
independent evaluation needs fresh data because these RE3 results have
already informed the design.

## Reproduce and verify

Use the project environment and the six existing RE1/RE2-OB registries.
On a fresh study workspace with the pinned catalog and prior registries,
freeze **before** acquiring RE3 telemetry. The downloader reads the locked
roster and skips existing files.

```powershell
.\.venv\Scripts\python.exe -B scripts/run_independent_replay.py --freeze
.\scripts\download_independent_replay.ps1
.\.venv\Scripts\python.exe -B scripts/run_independent_replay.py
```

For the completed run, use the following offline checks.

```powershell
.\.venv\Scripts\python.exe -B scripts/run_independent_replay.py --verify-only
.\.venv\Scripts\python.exe -B scripts/audit_replay_misses.py
Start-Process ".\reports\generated\independent_replay\index.html"
```

The private plan, input bindings, event batch and results are under
`data/private/splits/re3_replay_v1/`. The generated report directory
contains HTML, JSON and four CSV tables for overall, scenario, incident
and paired results. Verification reruns the detector and compares existing
files without replacing them. Keep private records and generated artifacts
out of Git. Opaque IDs vary between independent workspaces.

The pinned pandas version warns about the future removal of the
`verify_integrity` argument to `set_index`. The frozen runner retains this
duplicate-catalog check. Upgrade it in a new protocol version.
