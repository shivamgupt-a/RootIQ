# Run and verify RootIQ

Run commands from the repository root. The portable demo and the default
container both work without RCAEval. Only the container runs the API.

## Build the offline demo

Complete [Windows setup](../README.md#windows-setup) and install Node.js
22.12+ with npm. The build needs network access to install packages.
Once built, the file works offline with JavaScript enabled.

```powershell
npm.cmd --prefix dashboard ci --ignore-scripts
npm.cmd --prefix dashboard run build
.\.venv\Scripts\python.exe -B scripts/build_demo.py
node dashboard/tests/portable.mjs
Start-Process ".\artifacts\RootIQ-demo.html"
```

The [builder](../scripts/build_demo.py) generates six synthetic metric
series, runs the Python replay engine and embeds the resulting events,
compiled dashboard, styles, font and notices. It reads no recordings.
Share just `artifacts/RootIQ-demo.html`. Rebuild after changing the UI or
engine. The [offline check](../dashboard/tests/portable.mjs) executes the
bundle in a simulated DOM with network requests blocked.

### One-minute walkthrough

| Elapsed time in the demo | What to inspect |
| --- | --- |
| 07:00 | Start here. Open **Evidence** and compare checkout CPU with payment latency. Each score uses the metric's own baseline. |
| 06:59 | Return to **Investigation** and rewind one second with the timeline. The alert is visible but the ranking disappears. |
| 04:30 | Six consecutive five-second bins confirm the change that started at 04:00. The longer diagnosis window is still open. |
| 08:50 | A second alert follows a 30-second spike in cart CPU. |
| 11:20 | The spike barely affects the three-minute median. RootIQ reports **No qualifying shift**. |

The whole synthetic event history is in the file. Rewinding changes the
display. The server check below separately tests the engine with a truncated
input so it cannot read the final measurement.

## Run the full stack

Use Docker Compose v2 with Linux containers and an available port 8000.

```powershell
docker compose config --quiet
docker compose up --build --wait
Invoke-RestMethod http://127.0.0.1:8000/health
py -3.12 scripts/check_release.py
```

Open the [dashboard](http://127.0.0.1:8000/) and
[API explorer](http://127.0.0.1:8000/docs). Zero recordings is expected.
This dashboard sends a single synthetic checkout shift to the API on
startup. The offline demo includes the additional cart spike.

The [HTTP check](../scripts/check_release.py) uses only Python's standard
library. On Linux run `python3 scripts/check_release.py`. It fetches the
dashboard and assets, checks the catalog, then sends an independent cart
example ending at second 419 and again at 420. Only the latter may include
a diagnosis. Its evidence must match the known-onset endpoint.

```powershell
docker compose logs rootiq
docker compose down
```

The [image](../Dockerfile) builds React in a Node stage. Python serves both
the compiled dashboard and FastAPI as UID 10001. [Compose](../compose.yaml)
publishes only on loopback, drops capabilities, mounts no host data and
uses a read-only filesystem. Keep this unauthenticated service local.
The separate [API-only image](api.md) remains available.

### Optional development recordings

After building the image and stopping Compose, verify the existing
[development archive](replay.md) before starting the recorded mode.
Stop if verification fails. Mount only the blind replay file.

```powershell
.\.venv\Scripts\python.exe -B scripts/run_replay.py --verify-only
if ($LASTEXITCODE -ne 0) { throw "Replay verification failed" }
$archive = (Resolve-Path ".\reports\generated\replay\replay.json").Path
docker run --rm --read-only --cap-drop ALL --security-opt no-new-privileges:true `
  -p 127.0.0.1:8000:8000 `
  --mount "type=bind,source=$archive,target=/app/reports/generated/replay/replay.json,readonly" `
  rootiq:local rootiq.api:create_app
```

Check for nine recordings in a second terminal and follow the
[recording 01 walkthrough](dashboard.md). Stop with **Ctrl+C**. Keep the
archive, generated reports, labels and raw telemetry out of public artifacts.

## GitHub Actions

[RootIQ CI](../.github/workflows/ci.yml) runs on pull requests, pushes to
`main` and manual dispatch. The test job installs locked dependencies,
checks Python, tests both players, builds the UI and verifies the offline
demo. Its **RootIQ-offline-demo** artifact expires after 14 days.
The container job builds the image, waits for health, checks the non-root
user and absence of a dataset, and runs the HTTP check.

Check both jobs before sharing a release. CI uses synthetic fixtures.
Reproducing the frozen evaluations separately requires the
[local experiment records](../README.md#verify-both-final-evaluations-offline).
