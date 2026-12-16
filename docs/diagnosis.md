# Reading a RootIQ diagnosis

Use an incident report to decide which service to inspect first and which
observations support that choice. Each report compares two 180-second windows
around a known onset. It describes a recorded incident. It cannot establish
causation, classify the failure or detect an incident as it happens.

## Generate the reports

Complete the [RE2 final test](re2_test.md#run-and-verify) first. Run the
following command in PowerShell from RootIQ.

```powershell
.\.venv\Scripts\python.exe -B scripts/run_re2_diagnosis.py
```

Open `reports/generated/re2_diagnosis/index.html` directly in a browser.
The index orders incidents by the difference between the two highest
positive scores. Tied leaders have a gap of zero. An incident with fewer
than two positive scores has no gap and appears after the paired cases.

Each incident has an HTML page and a JSON record. The short ID on the
index opens a page with the complete opaque ID. The JSON index contains
the same ordering. Generated records stay local under the ignored
`reports/generated/` directory.

## Worked example from the closest ranking

In this incident, the frontend had the larger absolute latency change.
Why did RootIQ rank the product catalogue higher? Follow the evidence
links in the summary to read the two rows below. The latency series are
different percentiles, so comparing their raw values alone would be
misleading.

| Recorded measure | Product catalogue | Frontend |
| --- | ---: | ---: |
| Metric | `productcatalogservice_latency-90` | `frontend_latency-50` |
| Median before | 0.00438013 | 0.0452251 |
| Median after | 0.219954 | 1.41918 |
| Absolute change | 0.215574 | 1.37396 |
| Threshold | 0.000657019 | 0.00678377 |
| Score | 0.996952 | 0.995063 |

The [frozen metric rule](../src/rootiq/ranking/fusion.py) compares each
metric with its own baseline. Its threshold is three times the larger of
the reference scale and 5% of the absolute reference median. The reference
scale uses scaled median absolute deviation, then interquartile range or
standard deviation if needed. A constant reference uses the relative floor.

When the absolute shift exceeds the threshold, the score is
`1 − threshold / absolute shift`. Otherwise the score is zero. The threshold
accounts for about 0.30% of the change for the product catalogue and 0.49%
for the frontend. This gives the product catalogue a lead of about 0.00189.
The scores carry no calibrated probability of being the root cause.

A useful next check is to compare the frontend's time waiting for downstream
requests with time spent inside the product catalogue. This would require
trace evidence. The metrics-only report suggests that check without claiming
that traces have already established a dependency or cause.

## Reading the evidence

- The leading charts display 10-second medians in recorded units. The two
  charts have separate vertical scales. A cross marks a bin with no samples.
  A known onset separates the windows. The left boundary is included and
  the right boundary is excluded in each window.
- The full-window medians determine scores. Display bins never affect ranking.
  Each metric requires at least 120 observations on both sides. The evidence
  table includes metrics observed on at least one side.
- Each service uses its highest qualifying metric score. The evidence link
  goes to the exact metric used. Every evidence ID is local to one incident.
  The signed change in the table is the after median minus the before median.
- Missing evidence and observed zero shifts remain distinct. Both are
  unranked. Equal positive scores take the last occupied rank. If the top
  score is tied, all leaders appear. Without any positive score the report
  abstains and suggests checking coverage and onset alignment.
- Suggested checks are deterministic prompts based on the leading metric
  family. They are investigation steps, with no automated remediation.

## Reuse and verification

The [local runner](../scripts/run_re2_diagnosis.py) verifies the private
test records in read-only mode. Verification already runs the frozen
predictor, so the [diagnosis code](../src/rootiq/diagnosis.py) reuses the
fresh rankings, service evidence and metric evidence. It uses the opaque
ID, blind metrics and known onset for each incident. Labelled evaluation
tables and generated CSVs stay outside the explanation step. The runner
checks every rank, score and signal count against the saved predictions
before writing the first page.

For a separate prepared recording, call the standalone function with a
timezone-aware onset and a frame from `rootiq.data.load_metrics`.
Timestamps must be unique, timezone-aware and sorted. The frozen RE2
predictor checks that the recording extends from at least 180 seconds
before onset through at least 180 seconds after it. The final boundary
confirms coverage and contributes no value to the score. Missing readings
are allowed. Infinite readings are rejected.

```python
from rootiq.data import load_metrics
from rootiq.diagnosis import diagnose


def explain_recording(incident_id, metrics_path, onset):
    return diagnose(incident_id, load_metrics(metrics_path), onset)
```

The ID must be `inc_` followed by 32 lowercase hexadecimal characters.
The JSON-compatible result includes `leaders`, `outcome`, `score_gap`,
`services`, `evidence`, `references` and `next_checks`. A service's
`evidence_id` resolves to the matching evidence row. The batch runner adds
SHA-256 hashes for the blind metrics, frozen protocol and prediction file.
It does not export private source names, injection timestamps or labels.
