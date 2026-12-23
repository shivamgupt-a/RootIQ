# RootIQ REST API

The API has two input paths. The analysis endpoints run the Python engine
on one request at a time per analysis slot. The recorded endpoints serve
a validated in-memory snapshot of the [development replay](replay.md).
Neither path accepts a filename, URL or private evaluation registry.

## Start the service

Use [Windows setup](../README.md#windows-setup) on a fresh checkout.
For an existing RootIQ environment, install the API dependencies with
the following command from the repository root.

```powershell
.\.venv\Scripts\python.exe -m pip install -c requirements-lock.txt -r requirements-api.txt
```

The original dependency lock is an input to the frozen evaluation. The
separate API requirements preserve that checksum.

For a demo without a dataset, start the analysis server.

```powershell
.\.venv\Scripts\python.exe -B -m uvicorn rootiq.api:analysis_app --factory --host 127.0.0.1 --port 8000 --no-access-log
```

For recorded incidents, stop the demo with **Ctrl+C** and run the following.
If the local replay has never been generated, follow the
[replay preparation steps](replay.md#run-the-development-experiment) first.

```powershell
.\.venv\Scripts\python.exe -B scripts/run_replay.py --verify-only
.\.venv\Scripts\python.exe -B -m uvicorn rootiq.api:create_app --factory --host 127.0.0.1 --port 8000 --no-access-log
```

Open [Swagger UI](http://127.0.0.1:8000/docs) or
[the OpenAPI schema](http://127.0.0.1:8000/openapi.json). Swagger UI may
need internet access to load its browser assets. The HTTP examples below
work offline.

## Analyze a new recording

Run this in a second PowerShell terminal. The example has 421 one-second
measurements with a CPU increase at second 240.

```powershell
$base = "http://127.0.0.1:8000"
$body = @{
    incident_id = "inc_00000000000000000000000000000000"
    metrics = @{ cart_cpu = (@(1) * 240) + (@(5) * 181) }
}
$auto = Invoke-RestMethod -Uri "$base/v1/replay" -Method Post -ContentType "application/json" -Body ($body | ConvertTo-Json -Depth 5)
$auto.events | Select-Object kind, alert_id, second
$auto.events[1].result.explanation

$body.onset_s = 240
$known = Invoke-RestMethod -Uri "$base/v1/diagnose" -Method Post -ContentType "application/json" -Body ($body | ConvertTo-Json -Depth 5)
$known.services | Format-Table service, rank, score, evidence_id
```

Automatic replay needs only the opaque ID and metrics. The alert at second
270 has 30 seconds of supporting measurements. The result at second 420 uses
180 seconds on each side of the estimated onset. Submit only the prefix you
want analyzed. A request ending at second 419 returns the alert alone.

For direct diagnosis, `onset_s` is an integer offset supplied by the caller.
The recording must extend through the closing boundary, even though the
boundary value is excluded from the score.

- Use `inc_` plus 32 lowercase hexadecimal characters as the ID.
- Send 1–80 equally long arrays of 1–4,201 finite numbers or JSON
  `null` values. Array position zero marks the first second. Keep missing
  seconds in position. Numeric strings and booleans are rejected.
- Use supported metric names such as `cart_cpu`, `shop_latency-90`,
  `db_mem`, `cache_diskio` or `worker_socket`. Names are limited to
  96 characters. The absolute value limit is 10³⁰.
- POST bodies require a Content-Length and have an 8 MiB limit. Two analysis
  slots are available per server process. Submitted recordings never enter
  the saved catalog.

## Inspect a saved recording

All playback offsets are inclusive elapsed seconds. Omit `through_s` to
see the full saved timeline. Use the catalog to obtain IDs. The following
example follows recording 01 in the nine-recording development archive.

```powershell
$base = "http://127.0.0.1:8000"
Invoke-RestMethod "$base/health"
$catalog = Invoke-RestMethod "$base/v1/recordings"
$first = "$base/v1/recordings/$($catalog[0].incident_id)"
Invoke-RestMethod "$first/alerts?through_s=765"
Invoke-RestMethod "$first/alerts/A003/rankings?through_s=915"
$event = Invoke-RestMethod "$first/alerts/A003/diagnosis?through_s=915"
$event.result.leaders
$event.result.next_checks
```

A003 appears at second 765. Asking for its ranking at second 914 returns
HTTP 409. At second 915 the leading service is `checkoutservice`. Follow
each service's `evidence_id` to the corresponding row in `result.evidence`.
An abstention is a completed result with no positive evidence.

| Method and path | Returns |
| --- | --- |
| GET `/health` | Service status and recording count |
| GET `/v1/recordings` | Opaque IDs, durations and metric counts |
| GET `/v1/recordings/{incident_id}/replay` | Visible checks and events |
| GET `/v1/recordings/{incident_id}/alerts` | Alerts with triggering measurements |
| GET `/v1/recordings/{incident_id}/alerts/{alert_id}/rankings` | Service ranks, scores and evidence IDs |
| GET `/v1/recordings/{incident_id}/alerts/{alert_id}/diagnosis` | Explanation, evidence, rankings and next checks |
| POST `/v1/replay` | New automatic replay, including any completed diagnoses |
| POST `/v1/diagnose` | New diagnosis with caller-supplied onset |

HTTP 404 means the recording is unknown or the alert has not appeared.
HTTP 409 means the alert exists without a diagnosis at that time, including
alerts with insufficient follow-up at the end. HTTP 411 and 413 indicate a
missing length or oversized body. HTTP 422 indicates invalid input.
HTTP 503 indicates occupied analysis slots. Retry after the indicated delay.

## Data boundary and optional container

Use this unauthenticated API on loopback for local development. The recorded
server reads only `reports/generated/replay/replay.json` at startup. Restart
it after regenerating the archive. Startup checks cover the detector
settings, trigger bins, event timing and diagnoses. A rise in confirmed
signals outside cooldown sets a lower bound on fresh triggers. The loader
rejects an alert stream that falls below that bound. A diagnosis can
remain pending if the recording ends before its due time.

The loader checks sample counts, median changes, threshold decisions,
metric ownership, ranks, score gaps and evidence links in the explanation
and suggested checks. Counts alone cannot identify every change of signal
or verify the original measurements. Use `scripts/run_replay.py --verify-only`
to recompute the whole archive against trusted source telemetry.

For a container with Docker Desktop in Linux container mode, run from RootIQ.
The build excludes private data and generated reports. The process runs
under a numeric non-root user. Mount only the blind archive, read-only.

```powershell
docker build -f Dockerfile.api -t rootiq-api:local .
$archive = (Resolve-Path ".\reports\generated\replay\replay.json").Path
docker run --rm --read-only -p 127.0.0.1:8000:8000 --mount "type=bind,source=$archive,target=/app/reports/generated/replay/replay.json,readonly" rootiq-api:local
```

## Regression tests

```powershell
.\.venv\Scripts\python.exe -B -m pytest -q tests/test_api.py
```
