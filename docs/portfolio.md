# RootIQ project case study

## When should an alert name a service?

In a distributed checkout, payment latency can rise alongside checkout
CPU. A large change tells an engineer where to start looking. It cannot
by itself explain which component failed. RootIQ keeps the initial alert,
the later service ranking and the measurements behind that ranking separate.

[Replay the synthetic example](release.md#one-minute-walkthrough) to see
both outcomes. Sustained checkout CPU growth produces a ranking. A brief
cart CPU spike also triggers an alert, but the longer analysis finds no
qualifying shift.

## Three engineering decisions

**Split by scenario.** RCAEval repeats injected faults. A random split
could put near-identical scenarios on both sides of an evaluation. RootIQ
kept repetitions together within each dataset of 125 RE1 and 90 RE2
Online Boutique recordings. The respective tests cover five and six
scenarios. Two RE2 test combinations also appeared in RE1 training.

**Measure early alerts alongside ranking.** On the
[RE1 test](../README.md#final-test-evaluation), both statistical settings
ranked the injected service first in 19 of 25 incidents and in the top
three in all 25. The selected setting reduced pre-injection checks with
alerts from 21 to 8. These checks cover a short interval and cannot
estimate a production false-positive rate.

**Keep a simpler method when extra signals tie.** In the
[eight-method comparison](re2_validation.md#validation-results),
metrics alone tied the best graph variant on validation. The fixed
metrics-only rule then ranked the injected service first in
[18 of 18 RE2 test incidents](re2_test.md#held-out-results).
Both test experiments used known injection times. Locating the service
also leaves the fault type open. In one validation scenario, latency
was the strongest signal for a CPU fault.

## What changed when the onset was hidden?

In [nine development replays](replay.md), the first qualifying alert
arrived a median of 45 seconds after injection. The corresponding
diagnosis arrived a median of 195 seconds after injection. Eight ranked
the injected service first. The engine also raised 24 alerts before
injection across six recordings. These examples informed development.
In [30 new RE3 Online Boutique recordings](independent_replay.md), the frozen
detector matched 27 incidents. The injected service ranked first in 19 of 30.
The [published ranking comparison](published_benchmark.md) then tested
30 new Sock Shop recordings. RootIQ ranked the injected service first in
25 replays, compared with 20 for filtered N-Sigma. On Online Boutique
with known onset, filtered N-Sigma led 27 to 22. Preprocessing and timing
both affected the ranking comparison.

## Portfolio summary

**RootIQ | Python, pandas, NumPy, scikit-learn, FastAPI, React, TypeScript**

- Compared robust statistics and Isolation Forest on microservice telemetry,
  grouping repeated fault scenarios to prevent overlap across training,
  validation and test sets.
- Evaluated known-onset service ranking on RCAEval Online Boutique, placing
  the injected service in the top three for 25/25 RE1 test incidents and
  first for 18/18 RE2 test incidents.
- Benchmarked RootIQ against N-Sigma and BARO ranking adaptations on 60
  RE3 incidents across two applications, with shared alert times and
  a separate known-onset comparison.
- Built an interactive replay dashboard and FastAPI endpoints that expose
  alert timing, ranked services, metric-level evidence and abstentions.

## Short interview walkthrough

> I wanted to know how soon an engineer could trust a service ranking
> after an alert. At 04:30 in this demo, six short windows confirm a CPU
> shift. The detector can alert, but it still needs more data to compare
> three minutes before and after the estimated start. At 07:00 checkout
> ranks first. Rewind one second and the ranking disappears. The second
> spike is shorter, so the detector alerts and the ranker abstains.
> That distinction matters when reading the benchmark. With the start time
> supplied, RootIQ ranked the right service first in 29 of 30 Sock Shop cases.
> When the detector estimated it from telemetry, the count fell to 25.
