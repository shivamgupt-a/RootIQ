# Initial incident EDA: methods and interpretation

## Scope

The executed report is `reports/generated/eda_initial/index.html`. It uses the
existing blind metrics and the private injection timestamp for retrospective
development analysis. It does not download additional incidents or modify inputs.
Catalogue-wide coverage describes metadata, not measurements from all cases.

## Reproduce

```powershell
.\.venv\Scripts\python.exe -B scripts/run_initial_eda.py
```

Defaults: 10-minute adjacent comparison windows, 500 bootstrap draws, 60-row
moving blocks for this one-second recording, and random seed 42. The script also
compares 5- and 20-minute windows. No future observations enter reference scales.

Code locations:

- `src/rootiq/eda/analysis.py`: window selection, descriptors, bootstrap,
  correlations, coverage, and sensitivity.
- `src/rootiq/eda/report.py`: figures and standalone HTML report.
- `scripts/run_initial_eda.py`: local orchestration, provenance checks, exports.
- `tests/test_eda.py`: statistical safeguards and comparison-boundary tests.

## Read the report in this order

1. Full-resolution overview: examine resource changes and application symptoms.
2. All-metric heatmap: compare signed changes across the recording.
3. Matched distributions: inspect spread, tails, and changes beyond averages.
4. Inventory: distinguish absent, constant, and varying measurements.
5. Differenced correlations: examine co-movement without interpreting it as causation.
6. Window sensitivity: check whether descriptions depend strongly on window length.
7. Uncertainty table: inspect block intervals before asserting stable changes.
8. Complete family atlas: inspect every original series, including brief spikes.

## Statistical choices

For each metric, compare `[injection - 10 minutes, injection)` with
`[injection, injection + 10 minutes)`. Both contain 600 timestamps here.
The final observation at the end of the 70-minute recording is retained in raw
plots but does not create unequal primary-window counts.
An evenly sampled window can end one sampling interval before its excluded
endpoint. Both primary windows need at least 30 timestamps each. The analysis
skips optional window lengths that lack coverage or enough timestamps.

The signed standardized median change is:

```text
(comparison median - reference median) / reference scale
```

Reference scale is `1.4826 * MAD`, falling back to `IQR / 1.349`, then standard
deviation. All are calculated from the reference window only. If none exceeds a
floating-point roundoff tolerance, the reference is treated as numerically
constant and its standardized change remains undefined. Raw changes are retained.

The heatmap applies a signed logarithm to make small and large deviations visible
together. The 10-second display bins start at multiples of 10 seconds relative
to injection. A bin never mixes readings from before and after injection.
Statistical comparisons use the original rows. Brief error spikes can disappear
in the heatmap, so inspect the raw overview and error atlas.

Correlations are calculated separately for reference/comparison periods, using
both levels and first differences. No service dependency is inferred from them.
The report avoids independent-row p-values because repeated observations and
temporal dependence would make those assumptions inappropriate.

Moving-block bootstrap intervals resample contiguous blocks separately within
the two windows. They describe uncertainty in a median difference within this
recording. They do not turn one incident into hundreds of independent failures.
Only six metrics selected by observed shift receive intervals; the results are
exploratory and subject to that selection.

The first confirmed excursion is a descriptive, unvalidated threshold heuristic:
ten consecutive recorded rows more than five reference scales from the reference
median. It is not a trained detector, production detection delay, or a calibrated
root-cause probability. Constant-reference metrics are not forced through it.

## Findings to understand

- The most pronounced median shift is the injected service's CPU metric.
- Its CPU series also has an earlier pre-injection excursion. Earliest unusual
  behaviour is not automatically the labelled failure origin.
- Three metrics are constant across the recording; five are numerically constant
  in the recent reference window. These are different feature-selection questions.
- Many adjacent values repeat. Recorded cadence and fresh independent information
  are different properties.
- Cart latency has a positive point estimate but a block interval spanning zero.
  This case does not establish a stable latency increase or a causal path.
- Error activity appears before injection as well as after it.

Exact measured values, intervals, software versions, file hashes, elapsed time,
and quality statistics are in `reports/generated/eda_initial/summary.json` and
the exported CSV tables.

## Consequences for modelling

Start with a pre-reference robust statistical baseline. Keep raw evidence and
missingness indicators. Treat constant references explicitly. Add persistence
while accounting for repeated measurements. Verify metric units and aggregation
semantics before attaching percentage, byte, or millisecond labels.

Inspect additional development incidents before choosing thresholds or models.
Fit feature-selection policies on permitted development data, not on this case's
full recording. Keep all windows from an incident together and group repetitions
of related fault scenarios during evaluation. This incident remains development-only.

## Efficiency and file boundary

One 1.6 MB metric frame is analysed. The bootstrap is limited to six metrics;
49-metric correlations are calculated once for each period/representation.
Figures use a noninteractive backend and are closed after saving.
The HTML embeds its PNGs and requires no server or CDN.

All outputs, font caches, and temporary paths remain inside RootIQ. Source and
blind file hashes are checked before and after execution. The dataset is unchanged.
