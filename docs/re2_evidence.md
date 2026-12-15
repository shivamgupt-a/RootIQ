# RE2 Online Boutique evidence

## Scope and reproduction

The [RCAEval catalogue](https://huggingface.co/datasets/phamquiluan/RCAEval)
at revision `8b6c06a7a15bcecdbf70b611a13b789c5925dc17` contains 90 RE2-OB
incidents. We selected the first repetition of three different service and
fault combinations before downloading their telemetry. Keep every repetition
of these three scenarios in development when creating a future RE2 split.

| Recording | Development scenario | Log messages | Spans | Missing status | Unresolved parent |
| --- | --- | ---: | ---: | ---: | ---: |
| 1 | Checkout CPU stress | 171,322 | 391,997 | 18,374 | 7 |
| 2 | Currency network delay | 161,224 | 383,583 | 18,098 | 0 |
| 3 | Recommendation socket failure | 131,908 | 303,835 | 14,283 | 1,527 |
| Total | Three recordings | 464,454 | 1,079,415 | 50,755 | 1,534 |

Use the [setup and download commands](../README.md#re2-logs-and-traces)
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
cutoff before use in replay or diagnosis. RE2 ranking and fusion still require
their own scenario split and evaluation.
