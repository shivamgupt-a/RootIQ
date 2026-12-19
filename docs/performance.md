# API performance and resource use

How long does it take to analyze a recording that is already available?
This benchmark sends complete metrics to [FastAPI](api.md) on loopback.
A successful replay includes detection and every completed diagnosis.
The known-onset endpoint receives the start time and returns one diagnosis.
The [evidence collection delays](independent_replay.md) are a separate clock.

## Local results

Measured on 19 December 2026 using the API from commit `a323f97` on Windows 11
with an Intel Core Ultra 5 125H, 18 logical CPUs and Python 3.12.5. The run
used NumPy 2.5.5, pandas 3.1.2, FastAPI 0.168.1, Uvicorn 0.58.0 and
Pydantic 2.14.4. All **1,016 timed HTTP responses** matched their respective
warmups. Each development input was timed 12 times per endpoint.

| Metrics × samples | Endpoint | Calls | p50 ms | p95 ms | Calls/s | CPU % of one core | Peak MiB |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Development mix | diagnose | 108 | 113.15 | 142.67 | 8.96 | 95.53 | 125.57 |
| Development mix | replay | 108 | 529.19 | 1,328.15 | 1.71 | 94.75 | 137.34 |
| 8 × 721 | diagnose | 100 | 26.67 | 39.33 | 35.59 | 98.42 | 109.22 |
| 8 × 721 | replay | 100 | 31.37 | 49.73 | 29.16 | 94.30 | 110.80 |
| 40 × 721 | diagnose | 100 | 66.72 | 87.75 | 14.61 | 94.31 | 111.23 |
| 40 × 721 | replay | 100 | 82.75 | 94.95 | 12.03 | 94.89 | 117.31 |
| 80 × 721 | diagnose | 100 | 111.61 | 130.90 | 8.69 | 95.95 | 113.12 |
| 80 × 721 | replay | 100 | 143.54 | 168.58 | 6.94 | 94.71 | 125.57 |
| 80 × 4,201 | diagnose | 100 | 168.20 | 193.49 | 5.84 | 94.99 | 132.99 |
| 80 × 4,201 | replay | 100 | 367.15 | 478.80 | 2.42 | 87.40 | 145.73 |

At 721 samples, increasing the width from 8 to 80 metrics raised median
replay time by 4.58×. At 80 metrics, extending the recording from 12 to 70
minutes raised it by another 2.56×. Even the largest synthetic recording
produced just one diagnosis. The development mix includes repeated alerts.

These results describe a single local run with warm processes, one client
and repeated inputs. Power settings, background work and hardware can
affect timings. The p95 describes the sampled requests. The nine
development recordings cannot establish production latency, concurrent
capacity or performance on unseen incidents.

## Where replay spends time

Three development recordings each contain 49 metrics and 4,201 samples.
Compare their completed diagnoses and median HTTP response times.

| Recording | Diagnoses | Median replay ms |
| --- | ---: | ---: |
| 04 | 5 | 541.25 |
| 05 | 16 | 1,286.57 |
| 09 | 16 | 1,287.48 |

A separate Python `cProfile` run on the in-memory replay function found
that diagnosis accounted for about 93% of profiled time on recordings 05
and 09. The [per-metric evidence loop](../src/rootiq/ranking/fusion.py)
alone accounted for 71–72% of total profiled time **within** that diagnosis
work. These are nested costs. Profiling adds overhead and excludes HTTP.

The first optimization to evaluate is computing window statistics across
columns together. Compare the candidate with the frozen scorer on missing
values, constant references, threshold boundaries, evidence and ties
before using any speedup. The benchmark leaves scoring and alert rules unchanged.

## Reproduce the measurements

Follow [Windows setup](../README.md#windows-setup) with the API dependencies.
Run from the repository root on an otherwise idle machine. Keep the power
mode unchanged. The runner starts and stops its own servers on ephemeral
loopback ports. No dashboard build or Docker installation is needed.

```powershell
.\.venv\Scripts\python.exe -B scripts/run_performance.py
Start-Process ".\reports\generated\performance\index.html"
```

The default run uses synthetic inputs only. To reproduce the complete
table, also prepare the [nine development recordings](replay.md#run-the-development-experiment)
and run the following command instead.

```powershell
.\.venv\Scripts\python.exe -B scripts/run_performance.py --development --requests 100
```

The [runner](../scripts/run_performance.py) replaces the local report in
`reports/generated/performance/`. Open `index.html` for the comparison and
expand a row for per-recording medians. `samples.csv` contains the ordered
request timings in nanoseconds. `measurements.json` includes raw timings,
process counters, payload sizes, software versions and source checksums.
Outputs omit metric values, incident IDs, labels and response bodies.

## Workloads and timing

- Four synthetic workloads keep eight services and one sustained CPU
  increase fixed. The series have a small deterministic oscillation.
  Adding metric families tests width. Extending the 80-metric recording
  tests duration. The largest case reaches both array limits of the API.
  The runner checks the alert at second 270, diagnosis at 420 and leading
  service `svc0`.
- The development mix rotates through the same three RE2 and six RE1
  training recordings in order. Source checksums and one-second spacing
  are verified before timing. Missing values stay null. Only
  `/v1/diagnose` receives the injection offset.
- Each workload and endpoint gets a fresh Uvicorn process, one server
  worker and one sequential client using HTTP keep-alive. OpenBLAS is set
  to one thread. Allow five warmups for a synthetic case or one rotation
  of nine development inputs. Timed calls round up to complete rotations.
- A monotonic timer starts before sending pre-encoded JSON and stops
  after reading the complete response. This includes server parsing,
  validation, analysis and serialization. File loading, client encoding
  and startup are outside the timer. Non-200 replies, missing diagnoses
  and differences from warmup responses fail the run.
- The median is p50. The p95 is the sorted latency at one-based position
  `ceil(0.95 × n)`. Throughput divides completed requests by measured batch
  wall time, including response comparisons. Server CPU time divided by
  this elapsed time gives utilization relative to one logical CPU.
- Peak memory is the operating system's process high-water mark through
  the last request, including imports, startup, warmup and native arrays.
  Windows reports peak working set. Linux and macOS use peak resident set.
  The client runs in a separate process. A peak does not measure allocation
  per request or prove memory stability under sustained load.

## Inspect the slow path

With development data prepared, use this separate profiling pass to
inspect cumulative call times. Columns in the profiler overlap when one
function calls another.

```powershell
@'
import cProfile, pstats, sys
sys.path.insert(0, "scripts")
from run_performance import development
from rootiq.api.schemas import Telemetry
from rootiq.replay import replay

cases = development()
for number in (4, 5, 9):
    case = cases[number - 1]
    data = Telemetry(incident_id=case["incident_id"], metrics=case["metrics"])
    profile = cProfile.Profile()
    profile.runcall(replay, data.incident_id, data.frame())
    print("Recording", number)
    pstats.Stats(profile).strip_dirs().sort_stats("cumulative").print_stats(
        r"\((replay|diagnose|metric_evidence)\)"
    )
'@ | .\.venv\Scripts\python.exe -B -
```
