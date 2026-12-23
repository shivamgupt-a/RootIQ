# RE2 Online Boutique evidence

## Scope and reproduction

The [RCAEval catalogue](https://huggingface.co/datasets/phamquiluan/RCAEval)
at revision `8b6c06a7a15bcecdbf70b611a13b789c5925dc17` contains 90 RE2-OB
incidents. We selected the first repetition of three different service and
fault combinations before downloading their telemetry. All nine incidents
from these three scenarios are now reserved for training.

| Recording | Development scenario | Log messages | Spans | Missing status | Unresolved parent |
| --- | --- | ---: | ---: | ---: | ---: |
| 1 | Checkout CPU stress | 171,322 | 391,997 | 18,374 | 7 |
| 2 | Currency network delay | 161,224 | 383,583 | 18,098 | 0 |
| 3 | Recommendation socket failure | 131,908 | 303,835 | 14,283 | 1,527 |
| Total | Three recordings | 464,454 | 1,079,415 | 50,755 | 1,534 |

Use the [setup and download commands](experiments.md#re2-logs-and-traces)
once. To verify the existing files and regenerate the report offline, run
the following commands from RootIQ.

```powershell
.\.venv\Scripts\python.exe -B scripts/prepare_re2_development_set.py --verify-only
.\.venv\Scripts\python.exe -B scripts/run_re2_evidence.py
```

The plan hashes `configs/re2_development.json`, which contains only the
cohort selection. The analysis records its own time periods and alias in
`summary.json`. Preparation checks catalogue counts, timing, and equality of
each projected table with its blind copy. The private registry records the
hashes of nine source files, nine exports and three blind manifests.

## How to read the report

The report at `reports/generated/re2_evidence/index.html` links five CSV
tables and a provenance summary. Recording numbers follow the table above.

- `recordings.csv` accounts for the full recordings. Each has 1,441 metric
  timestamps. The three recordings have 72, 76 and 71 metric columns.
- `service_activity.csv` uses five minutes before injection and five minutes
  starting at injection. Each interval includes its start and excludes its
  stop. A span must also finish by the stop. Missing service evidence stays
  blank. The metric count includes observed socket and disk I/O columns here.
  The RE1 detector's feature definitions remain unchanged.
- `log_patterns.csv` counts messages per service, period and template.
  The exporter replaces numbers, IPv4 addresses, UUIDs and long hexadecimal
  strings, normalizes whitespace and hashes the result. It omits message
  text. Distinct messages can merge and variable strings can survive masking,
  so these counts describe recurring patterns. No severity is inferred.
- `trace_edges.csv` counts cross-service child spans over each full recording.
  Parents must match both the trace ID and parent span ID within the incident.
  There were 66,207 spans without a parent ID and another 1,534 with an
  unresolved parent. Only resolved cross-service pairs contributed to the
  463,327 linked children. Multiple child spans can belong to one request.
- `edge_comparison.csv` compares the union of observed and configured calls
  with the [versioned deployment manifest](https://github.com/GoogleCloudPlatform/microservices-demo/blob/v0.8.0/release/kubernetes-manifests.yaml).
  All three recordings contain the same nine observed pairs. Five match by
  exact name. Four more match if the trace service `frontendservice` refers to
  `frontend`. The other seven configured links lack direct trace evidence in
  this sample. Instrumentation gaps and deployment differences remain possible.

The [RCAEval trace format](https://github.com/phamquiluan/RCAEval/blob/main/docs/CONVERT.md#traces-otlpjson)
uses microseconds for start and duration. The loader cross-checks each start
with the millisecond field. Of 1,079,415 spans, 1,028,660 have a recorded status
and all observed codes are zero. Missing codes contribute to neither the
error count nor its denominator. A group with no known codes has no error rate.

## A useful counterexample

In recording 2, the 95th percentile of checkout span durations increased
from 78.249 ms to 473.111 ms. The injected delay was on the currency service,
whose recorded span duration at the same percentile changed from 0.254 ms
to 0.253 ms. Local span durations can miss time spent waiting outside a service.
The largest increase alone would be misleading for this incident.

These examples provide descriptive development evidence. Full-recording
edges can include future calls and must be recomputed at the observation
cutoff before use in replay or diagnosis.

## Frozen scenario split

The [split commands](experiments.md#re2-scenario-split) use the pinned catalogue,
the development plan and the private registry. No additional downloads are
needed. The catalogue contains five services crossed with six fault types and
three repetitions per combination. Every repetition, modality and derived
window inherits the partition of its scenario.

The 60/20/20 division gives each holdout six scenarios, one per fault type.
Each holdout covers all five services, so one service appears twice. Validation
and test repeat different services. Training retains three scenarios per fault
and either three or four per service. Each holdout contains 18 incidents but
only six distinct scenarios. This design measures performance on unseen
combinations of familiar services and fault types within Online Boutique.

The algorithm enumerates assignments of one service per fault, excluding
inspected scenarios. It orders eligible sets by SHA-256 of the seed, partition
name and sorted scenario keys. With seed 42 it takes the first validation set
that admits a disjoint, balanced test set and the first compatible test set.
The remaining scenarios go to training. Neither duration nor telemetry volume
influences the assignment.

The detailed manifest and its checksum live in `data/private/splits/` as
`re2_ob_v1.json` and `re2_ob_v1.json.sha256`. Reruns reconstruct the assignment
and verify its checksum and input hashes. The `--verify-only` option leaves
the manifest and reports unchanged. The development loader checks membership
before opening incident files once a split exists. The HTML and CSV reports
show aggregate counts and omit private case assignments.

### Window coverage

The catalogue lists both logs and traces for all 90 incidents. Two recordings
end 209 and 283 seconds after injection. Only 88 timestamp ranges cover the
five-minute periods used in the three-case study. All 90 cover three minutes
on either side of injection. The training audit uses that common duration.

## Training preparation

Follow the [PowerShell instructions](experiments.md#re2-training-data) after
creating the frozen split. The training script verifies the split, pinned
catalogue and development registry before resolving the download list.
With the development cohort in place, the 51 remaining incidents require
153 files. Adding `-DownloadOnly` to the downloader stops after the transfer.
Use `scripts/prepare_re2_training_set.py --prepare` to prepare cached files.

Preparation reuses the original three opaque IDs and saves the rest in
`data/private/re2_training_ids.json`. It checks row counts, metric dimensions,
timestamp bounds, span identity and timing. Each blind export must equal
its projection from the source. Only a complete cohort gets a registry at
`data/private/re2_training_set.json`. The registry includes SHA-256 hashes
of three sources, three blind exports and one blind manifest per incident.
Subsequent verification checks all 378 hashes without rewriting the exports.
Each incident is processed separately to limit peak memory use.

### Reading the training audit

The experiment harness supplies the injection time. The before window spans
180 seconds up to injection. The after window starts at injection and ends
180 seconds later. Both exclude their right endpoint. A span can end exactly
at that boundary but cannot start there or finish later. Statistics use
the recorded service names and the measurements available in each period.
The earlier five-minute development analysis remains separate.

| File in `reports/generated/re2_training/` | Contents |
| --- | --- |
| `windows.csv` | Application activity and service counts for both windows per incident |
| `service_coverage.csv` | Windows containing each signal type per service name |
| `service_activity.csv` | Service availability, log and template counts, span duration and status statistics |
| `metric_activity.csv` | Observed samples, median and 95th percentile for each metric in recorded units |
| `summary.json` | Source totals, window coverage, split and registry hashes |

Join the service and metric tables on `incident_id`, `period` and `service`.
The service table has one row per key. The metric table can have several.
Treat absent signals as missing evidence. An idle second can indicate low
traffic, and an unknown status gives no evidence about success or failure.
The audit counts active seconds across the application separately from
service coverage. It preserves `frontend` and `frontendservice` as distinct
names and applies no trace alias. The exported summaries contain no source
case names, fault labels, message text, span IDs or trace IDs.

### Measured training coverage

Across the 54 training incidents, every one of the 108 windows contains
metrics, logs and completed spans somewhere in the application. The totals
below cover the matched windows only.

| Period | Metric timestamps | Messages | Completed spans | Spans missing status |
| --- | ---: | ---: | ---: | ---: |
| Before injection | 9,720 | 1,178,090 | 2,685,351 | 126,239 |
| After injection | 9,720 | 1,075,745 | 2,448,352 | 115,289 |

At least one metric was present in every second of all 108 windows.
Logs covered every second of 103 windows. Completed spans started in every
second of 100 windows. The least active trace window had starts in 39 of
180 seconds. These are event counts, so a quiet period alone cannot identify
a collector failure.

Only four to six recorded service names per window had all three signals.
For example, `productcatalogservice` had metrics and spans in all 108 windows
and logs in just two. The [fusion study](re2_fusion.md) keeps this service
eligible when logs are missing and reports each signal's contribution.
