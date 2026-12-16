# Do caller slowdowns help locate the injected service?

In the 54 RE2 training recordings, adding evidence from observed calls to a
metric score with log support raised first-place hits from 43 to 46.
Requiring the callee's change to confirm before the caller's slowdown reduced
that count to 43. The order of the two measurements was often ambiguous or
the reverse of what the rule expected.

## Reproduce the comparison

Prepare the [RE2 training partition](../README.md#re2-training-data) once,
then run the following command from RootIQ in PowerShell.

```powershell
.\.venv\Scripts\python.exe -B scripts/run_re2_temporal_graph.py
```

The runner verifies the frozen split, registered files and blind exports.
Each incident supplies the same two [three-minute windows](re2_fusion.md)
used in the fusion comparison. The harness uses the known injection time
for alignment and passes elapsed times to the ranking code. It joins labels
only after scoring all 54 incidents across the 18 training scenarios.
The 18 validation and 18 test incidents remain reserved.

## How an observed call contributes

1. **Build a directed graph for each recording.** Join children to parents
   by trace ID and parent span ID inside each window separately. Both spans
   must start inside the window and finish by its end. Ignore unresolved
   links and same-service calls. Keep recorded names, including
   `frontendservice`. The previous deployment reference graph supplies no edges.
2. **Measure caller time.** For a call from A to B, count each distinct
   parent span once for B, even if A makes several attempts. Use its duration
   when both the parent and its first completed child for B are available.
   A parent that calls two distinct services can appear on both edges.
   Parent time includes other work, so it cannot isolate B's execution time.
3. **Confirm the callee's change.** Start with B's strongest positive
   [metric score](re2_fusion.md#how-the-scores-work). Compare ten-second
   medians with that metric's reference median and threshold. Require at
   least eight readings per bin and two consecutive changes in the same
   direction as the full-window shift. Record the end of the second bin.
4. **Confirm the caller's slowdown.** Require at least 30 parent observations
   on this edge in each window. The post-injection median must exceed
   1.25 times the preceding median. Two consecutive ten-second bins must
   also exceed that threshold with at least three observations each. Group
   calls by completion time and include the final cutoff in the last bin.
   Sparse or missing bins break both persistence checks.
5. **Compare the timing rules.** The graph control requires both confirmations
   in either order. The temporal graph additionally requires the caller to
   confirm strictly after the callee with a lag of at most 60 seconds.
   Same-bin confirmations give no temporal support.

This is a retrospective experiment. The full observation window determines
the strongest metric, direction and eligibility. The reported confirmation
times describe those selected signals and cannot measure online detection
delay. Different sampling and reporting delays can also reverse their order.

## How the score is calculated

Let M be the service's metric score and L its log score from the fusion study.
For a confirmed slowdown, S is `1 − 1.25 × before median / after median`.
The [ranking implementation](../src/rootiq/ranking/temporal.py) uses these
initial weights.

| Contribution | Calculation |
| --- | --- |
| Local metric | M |
| Log support when available | `0.25 × min(M, L)` |
| Support from one qualifying caller | `0.25 × min(M, S)` |

Add the local metric, optional log support and largest qualifying caller
contribution. Other callers do not compound the score. The rule considers
one direct hop and cannot repeatedly amplify evidence around a cycle.
Missing metrics remain unscored. Logs and edges alone cannot create a
candidate under this rule. This limits coverage when metric collection fails.
The maximum score is 1.5. Scores express relative suspicion and have no
probability calibration.

## What changed on training data

| Method | First | Top three | Top five | Mean reciprocal rank |
| --- | ---: | ---: | ---: | ---: |
| Metrics alone | 48 | 53 | 54 | 0.934 |
| Metrics and logs averaged | 48 | 53 | 54 | 0.937 |
| All available signals averaged | 28 | 42 | 45 | 0.664 |
| Metrics with log support | 43 | 50 | 54 | 0.866 |
| Graph with log support | 46 | 54 | 54 | 0.923 |
| Temporal graph with log support | 43 | 51 | 54 | 0.874 |
| Graph without logs, exploratory | 49 | 54 | 54 | 0.951 |
| Temporal graph without logs, exploratory | 47 | 53 | 54 | 0.927 |

The first three rows reproduce the earlier baselines. All methods retain all
54 incidents in the denominator. Only positive scores receive ranks. Tied
services take the last occupied position. Missing or unsupported roots
receive zero reciprocal rank.

Nine directed pairs appeared in each incident. The 486 checks cover
1,154,618 parent observations before injection and 1,049,999 after it.
Both signals confirmed in 146 checks. In 119, the caller confirmed first.
Eleven were simultaneous and three exceeded the lag limit. Only 13 checks
in seven incidents passed the temporal rule. Adding this rule to the graph
with log support improved the injected service's rank once, worsened it
ten times and left it unchanged in 43 incidents.

After inspecting the initial results, we repeated the two graph comparisons
without log support. The graph without the ordering constraint improved the
metric baseline's rank five times and worsened it once. The net gain in
first-place hits was one. Keep this as an exploratory candidate. Freeze
the validation candidates, evaluation metrics and selection rule before
opening new telemetry. Repetitions of the same scenario are related.

### A case where timing helped

In the second checkout delay recording, `checkoutservice_latency-90`
confirmed at 40 seconds. Median parent duration on the observed call
from `frontendservice` to `checkoutservice` rose from 102.856 ms to
2,489.973 ms and confirmed at 50 seconds. The ten-second lag qualified.
Checkout's score rose from 0.992 to 1.229. The email and payment calls
confirmed in the same bin as their respective callee metrics, so they
received no temporal support. Checkout rose from third on metrics and
second on the unordered graph to first on the temporal graph.

## Inspect an incident

Open `reports/generated/re2_temporal_graph/index.html`. Expand the
confirmation table and copy an incident ID.

- In `rankings.csv`, compare the candidate's contributions by method.
  Use the supporting caller and candidate service as the caller and callee
  in `edge_evidence.csv` to inspect counts, medians, times and exclusions.
- Match the service to `service_evidence.csv` and the strongest metric to
  `metric_evidence.csv`. These four tables exclude fault labels, message
  text and trace identifiers.
- Use `incident_results.csv` and `scenario_results.csv` to check the labelled
  outcome. `comparison.csv` uses metrics as its reference. `paired_changes.csv`
  states the reference separately for each comparison.
- `edge_summary.csv` groups calls across incidents. `summary.json` records
  the configuration, method list, source revision and input hashes.
