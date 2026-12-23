# RootIQ · Which service should an engineer inspect first?

Checkout CPU rises and payment requests slow down. Both services look
unhealthy. Which one should an engineer investigate first, and what
measurements support that choice?

RootIQ replays recorded telemetry, flags sustained changes and ranks
services by how far their metrics moved relative to normal variation.
In **60 RCAEval replays with the fault start time hidden**, the injected
service ranked first in **25 of 30 Sock Shop** incidents and **19 of 30
Online Boutique** incidents. A rank suggests where to look. Establishing
cause still requires investigation.

[Try the live demo](https://rootiq-demo.shivamgupt002.chatgpt.site) ·
[Inspect the architecture](architecture.md) ·
[Review the benchmark](published_benchmark.md) ·
[Check API performance](performance.md)

## One alert, two different decisions

![Synthetic incident at 07:00. Checkout leads payment. The evidence panel shows a CPU median increase from 1.001 to 12.08.](assets/checkout-replay.png)

In the [demo walkthrough](release.md#one-minute-walkthrough), start at **07:00**.
Select **E002** to inspect checkout CPU. The median rose from 1.001 to
12.08, well beyond its 0.2401 threshold. Payment latency also increased,
but its change was smaller relative to its own threshold. The next step
is to compare request traces across those services.

Rewind to **06:59**. The alert remains visible and the ranking disappears.
Six five-second intervals confirmed the change at **04:30**. Ranking
needs three minutes of follow-up after the estimated start at **04:00**.
A second, shorter CPU spike triggers an alert at **08:50**. At **11:20**,
the three-minute median has barely moved, so RootIQ declines to rank a
service. The demo uses synthetic measurements throughout.

## How the design was tested

| Decision | Evidence | Choice |
| --- | --- | --- |
| How to split repeated incidents | The same service and fault can recur in several recordings. | Keep repetitions together [within each dataset](scenario_split.md). Two RE2 test combinations also occur in RE1 training. |
| Which detector to use | On 75 RE1 training incidents, robust statistics ranked the injected service first 53 times and Isolation Forest 37 times. All six forest settings missed the [validation requirement](scenario_split.md#validation-selection) for top-three hits. | Require a statistical shift to persist for six five-second intervals. |
| Whether to require dependency data | Metrics alone and a graph variant both ranked the injected service first in [18 of 18 RE2 validation cases](re2_validation.md#validation-results). | Keep the metrics-only ranking rule. The dashboard map shows reference dependencies for investigation. |

With the fault start supplied, the selected approaches placed the injected
service in the top three in [25/25 RE1 test cases](scenario_split.md#final-test-evaluation)
and first in [18/18 RE2 test cases](re2_test.md#held-out-results).
These experiments held out five and six scenarios respectively.

## Does the ranking hold up when the start time is unknown?

Each entry counts first-place hits out of 30 recordings. The automatic
comparison gives every ranker the same RootIQ alerts. Misses remain in the
denominator. The known-onset comparison supplies the injection time.

| Application | Automatic RootIQ | Automatic filtered N-Sigma | Known onset RootIQ | Known onset filtered N-Sigma |
| --- | ---: | ---: | ---: | ---: |
| Sock Shop | **25** | 20 | **29** | 23 |
| Online Boutique | **19** | 18 | 22 | **27** |

The [full comparison](published_benchmark.md) also includes BARO ranking
and unfiltered baselines. The one-case lead on Online Boutique is small,
and the ordering reverses when onset is known. On Sock Shop, RootIQ won
more carts cases while filtered N-Sigma won more orders cases. The
experiment compares ranking rules under shared timing conditions.

## Three misses exposed a cooldown problem

On Online Boutique, 27 of 30 recordings had a qualifying alert within
180 seconds. In each miss, a Redis disk I/O alert used measurements from
both sides of the injection. It failed the matching rule but started a
60-second global cooldown that blocked a fresh signal from the injected
service.

A [follow-up experiment](checkpoint.md#cooldown-experiment) gave each
service its own cooldown on nine development recordings. Alerts rose
from 59 to 124, and no match arrived sooner. All nine already had a
match, so that experiment could measure alert cost but could not show
whether the alternative would recover misses.

A separate [notification grouping experiment](independent_replay.md)
reduced notifications from 176 to 124 while preserving all 27 matches
and their timing. Every recording still had an early notification.
Grouping runs after cooldown, so it could not recover the misses.
The API retains the original policy.

## Running the system

- [Python, NumPy and pandas](../src/rootiq/replay.py) process timestamped
  metrics. The [ranking rule](diagnosis.md) links each candidate to its
  strongest eligible metric and can abstain.
- [FastAPI](api.md) serves a [React and TypeScript dashboard](dashboard.md).
  [GitHub Actions](../.github/workflows/ci.yml) builds the Docker image,
  checks a non-root, read-only runtime and exercises the synthetic demo
  and API dashboard in Chrome.
- The [local benchmark](performance.md) timed 1,016 serial requests.
  Across nine development recordings, automatic replay took **529 ms
  median** and **1,328 ms p95** over 108 requests. Those timings measure
  processing of available telemetry. On the separate Online Boutique
  replay evaluation, matched incidents needed a median of **205 seconds
  of recorded time** from injection to diagnosis.
