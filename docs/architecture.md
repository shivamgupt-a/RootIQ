# How RootIQ investigates an incident

RootIQ answers two questions at different times. Has a measurement
changed persistently? Once enough follow-up data exists, which service
shows the strongest change relative to its own baseline?

```mermaid
flowchart LR
  subgraph Research
    A[RCAEval recordings] --> B[Prepare and validate]
    B --> C[Blind telemetry]
    B --> D[Private labels and scenario groups]
    C --> E[Frozen ranking experiments]
    E --> F[Saved predictions]
    D --> G[Evaluation]
    F --> G
  end
  C --> H[Development replay]
  H --> I[Blind event archive]
  H --> G
  I --> J[FastAPI]
  K[Submitted metrics] --> J
  J --> L[React dashboard]
  M[Synthetic metrics] --> N[Python replay engine]
  N --> O[Standalone HTML dashboard]
```

The development runner, API and demo builder call the same
[replay engine](../src/rootiq/replay.py). The archive stores its output
so recorded playback does not rerun analysis on every seek.

## Where the labels go

Preparation assigns opaque incident IDs. The split groups repetitions of
each service and fault together within each dataset. Training supports
exploration, validation selects a rule and the test partition evaluates
that frozen choice. See the [RE1 split](scenario_split.md) and
[RE2 protocol](re2_test.md).

The **known-onset** experiments supply the injection time for window
alignment. The ranker never receives the injected service as an answer.
In **automatic replay**, the engine gets only an incident ID and metrics.
A separate evaluator uses the private schedule to match the first qualifying
alert to each injection after playback. A later, better ranking cannot
replace a poor match.

## Follow one event

1. **Observe.** The [detector](replay.md#how-time-and-coverage-work)
   compares six consecutive five-second medians with the preceding four
   minutes. A missing candidate bin interrupts the run. A sustained
   one-sided shift can trigger an alert.
2. **Wait.** A shift beginning at 04:00 can trigger at 04:30.
   The estimated start is 30 seconds before confirmation. A diagnosis
   requires 180 seconds on each side of that estimate. With complete data,
   the first ranking appears at 07:00. An alert can remain pending at
   the end of a recording.
3. **Rank.** The [diagnosis rule](diagnosis.md) requires at least 120
   observations in each window for a metric. It compares the absolute
   difference between window medians with three times the larger of
   baseline noise and 5% of the absolute baseline median. Noise uses scaled
   median absolute deviation with interquartile range and standard deviation
   as fallbacks. Above threshold the score is
   `1 - threshold / absolute_change`. Otherwise it is zero.
4. **Explain.** Each service uses its strongest qualifying metric.
   Equal positive scores share the last rank they occupy. Missing data and
   measured zero shifts remain distinguishable. If no metric qualifies,
   the diagnosis abstains. The [dashboard](dashboard.md) links the score
   to its measurement and shows only events available at the playback time.

## Why the map is separate

[RE2 validation](re2_validation.md#validation-results) compared eight
methods. Metrics alone and the graph variant without logs each ranked the
injected service first in all 18 validation recordings. The selection
rule required a strict improvement to add the graph. The resulting API
uses metrics alone. The service map shows reference dependencies to help
plan a follow-up investigation. An edge does not establish which service
caused an incident.

## Serving boundaries

- [FastAPI](api.md) accepts in-memory metrics for automatic replay or a
  known-onset diagnosis. The optional catalog reads one validated replay
  snapshot at startup. A recording response contains the whole blind
  timeline. Playback controls manage visibility in the client.
- The [portable demo](release.md#build-the-offline-demo) contains a
  synthetic run and the compiled UI. It needs no server or credentials.
- Live collection, late-arriving samples, production alert rates and
  automated remediation remain outside the evaluated system.
