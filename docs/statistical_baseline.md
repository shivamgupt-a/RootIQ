# Statistical baseline: from EDA to a reusable detector

## What is implemented

A telemetry-only statistical detector now produces metric evidence and a service
suspicion ranking. It does not infer a causal graph or learn service labels.
The executed report is `reports/generated/statistical_baseline/index.html`.

An analogy: compare a patient's current measurements with an earlier reference,
then ask whether unusual readings persist. The loudest symptom still does not
necessarily identify the originating disease. Likewise, strong service evidence
is not proof that the service caused the incident.

## Reproduce

From RootIQ:

```powershell
.\.venv\Scripts\python.exe -B scripts/run_statistical_baseline.py
```

The already prepared development set requires no network access. A fresh checkout
can acquire the selected cases using `scripts/download_development_set.ps1`.
Create/verify its frozen split with `scripts/create_scenario_split.py` before
running the baseline. The baseline refuses held-out or unknown cases before
reading per-incident telemetry.
The existing dataset revision remains pinned. No dependency was added for this step.

## Data and scope

Six development incidents cover CPU stress, memory stress, network delay, packet
loss, and disk stress. They were selected by metadata coverage before inspecting
the additional measurements, with no search for favourable results.

Labels and original case names remain in `data/private/development_set.json`.
The private selection file reserves all six service/fault scenario groups for
development. Other repetitions of these groups must not become held-out tests.
The full RE1-OB catalogue now has a frozen 75/25/25 incident split. See
`docs/scenario_split.md`; all six inspected scenarios belong to training.

New cases contain `workload` and latency-percentile suffixes absent from the first
incident. The schema adapter maps those suffixes to component/family identities
while retaining original metric names and values. Unknown families are flagged
and excluded from candidates; a percentile field must not become a fake service.

## Experimental protocol

```text
injection - 5 minutes       injection - 1 minute      injection       +5 minutes
       |------ fit reference ------|-- normal check --|--- diagnosis ---|
```

This is explicitly known-onset/oracle diagnosis. The experiment harness uses
the injection timestamp to select windows, but passes only telemetry to the model.
It evaluates the normal check and post-injection window separately, resetting
persistence at each boundary. This is not continuous online detection.

The short RE1 incidents have only six pre-injection minutes, so the protocol uses
four reference minutes and one separate normal-check minute rather than assuming
every incident has a ten-minute baseline. No normal-check observations are fitted.

## Algorithm

1. Normalize times to UTC and validate numeric, unique, sorted observations.
2. Form five-second median bins, labelled at their right boundary.
3. Discard incomplete boundary bins and bins below 80% expected recorded coverage.
4. Fit each metric's centre and scale on completed reference bins only.
5. Score deviations in monitoring bins using the saved reference.
6. Require three consecutive threshold-exceeding bins.
7. Export metric evidence and aggregate it into service suspicion.

The scale uses `1.4826 * MAD`, then `IQR / 1.349`, then standard deviation.
A roundoff-only scale is treated as constant, not replaced by a tiny denominator.

```text
variable reference:
    strength = min(abs(bin median - reference centre) / reference scale, 100)

constant reference:
    unchanged -> 0
    changed   -> bounded strength of 5, identified as constant-reference evidence

metric score:
    90th percentile confirmed strength * fraction of completed bins confirmed

service score:
    sum of its two strongest metric scores / 2
```

A single available metric is padded with a zero second slot. The heuristic can
still favour correlated metrics or sustained background changes; it is a baseline.
Scores are not probabilities or calibrated confidence levels.

Defaults are in `configs/statistical_baseline.json`. They were recorded before
the additional case inspection and have not been optimized against these cases.

Three five-second bins represent sustained evidence over 15 seconds of recorded
time. Repeated values within or between bins are not claimed to be independent
new measurements. Missing bins break persistence. Extra future observations
cannot alter a result requested at an earlier cutoff.

## Missing data, constants, and abstention

- Missing fitted metrics remain unavailable; they are not filled as healthy zeros.
- Unseen metric fields are reported and do not silently refit the model.
- Metrics without enough reference coverage are explicitly insufficient.
- Unknown metric families are unsupported until an adapter is verified.
- Constant-reference departures have bounded evidence and a distinct type.
- A diagnosis abstains when no candidate has confirmed positive evidence.
- Zero-score candidate rows represent inventory, not supported suspects.

All observed eligible components are included, including infrastructure. The
candidate universe is not restricted to the five services chosen for injection.

## Measured development results

| Injected fault | Known source | Severity baseline source rank | Earliest-confirmation source rank |
| --- | --- | ---: | ---: |
| CPU | adservice | 1 | 1 |
| Memory | cartservice | 1 | 2 |
| Delay | checkoutservice | 1 | 4 |
| Packet loss | currencyservice | 4 | 5 |
| Disk | productcatalogservice | 1 | 2 |
| CPU | cartservice | 1 | 2 |

These six cases are development smoke checks. They do not establish generalization
or justify a resume claim of 83% benchmark accuracy.

Four normal-check intervals produce alerts: 36 of 66 completed bins across the
six one-minute checks. The bins are dependent and there are no dense metric-level
anomaly labels, so this is an operational proxy rather than a calibrated false-alarm
rate or anomaly-detection F1 score.

Normal-check evidence highlights changing memory measurements and latency tails.
The detector's fixed reference can mistake background changes for incident evidence.
In the packet-loss case, checkout latency and `main_mem` are stronger than the
currency-service evidence. This illustrates why anomaly severity and an originating
fault can differ; it does not establish a propagation graph.

Keep these failures in the report. Compare methods under frozen splits and equal
observation windows before selecting a better detector or adding graph reasoning.

## Interfaces and code

```python
from rootiq.detection import StatisticalDetector
from rootiq.ranking import rank_services

model = StatisticalDetector().fit(reference_frame)
evidence = model.score(monitoring_frame, cutoff=observation_end)
ranking = rank_services(evidence)
```

Both inputs are validated numeric DataFrames indexed by timezone-aware times.
Monitoring must follow the reference period. The detector does not accept paths,
root-cause labels, fault categories, source filenames, or an injection timestamp.

- `src/rootiq/detection/statistical.py`: fitting, causal bins, persistence, state.
- `src/rootiq/ranking/baselines.py`: severity and earliest-confirmation comparators.
- `src/rootiq/preprocessing/statistics.py`: scale estimation shared with EDA.
- `src/rootiq/data/schema.py`: verified metric-suffix adaptation.
- `scripts/prepare_development_set.py`: private selection and blind preparation.
- `scripts/run_statistical_baseline.py`: prediction export and subsequent label evaluation.
- `tests/test_statistical_detector.py`: temporal, schema, missing-data, state, and ranking checks.

Each report incident directory contains diagnosis JSON, metric evidence, normal-check
evidence, and two ranking CSVs. Reference states are JSON files under
`artifacts/statistical_baseline`; every saved state was reloaded and checked against
the original prediction. Raw and blind telemetry are hash-verified and unchanged.

## Your learning task

1. Open the baseline report and inspect the packet-loss miss.
2. Explain why checkout latency can outrank currency-service evidence.
3. Find one metric responsible for a pre-injection alert.
4. Explain why counting three bins is different from claiming three independent observations.
5. Explain the difference between a constant reference, missing telemetry, and no anomaly.
6. Load a saved reference state and identify which parameters came from past data.

The [training comparison](scenario_split.md#training-comparison) extends the six
development checks to all 75 assigned training incidents. Validation follows
once the model selection rule and alert budget are specified.
