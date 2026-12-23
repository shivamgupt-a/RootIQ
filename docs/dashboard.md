# Investigating an alert in RootIQ

The React and TypeScript dashboard runs at [http://127.0.0.1:8000](http://127.0.0.1:8000/).
FastAPI serves the compiled dashboard and the API on the same port.
For this walkthrough, [prepare the development replay](experiments.md#development-replay)
and [start the server with the archive enabled](README.md#run-the-dashboard).
The [synthetic demo](release.md#one-minute-walkthrough) has a different timeline.

## Follow the checkout CPU alert

1. Open **Investigation** and select **Recording 01**. The initial clock
   points to the first diagnosis with a ranked candidate. Here it is 15:15.
2. Choose **Restart** to start at zero. Use play, the speed selector or
   the previous and next event buttons. Orange diamonds mark alerts already
   seen. The playback clock is relative to the first measurement.
3. At 12:45, select **A003**. The chart shows the six five-second CPU
   medians that triggered the alert. The estimated onset was 12:15.
   A002 also received its diagnosis at 12:45. Use the alert selector or
   **Alert history** to inspect the two events separately.
4. Move to 15:15. The diagnosis now ranks `checkoutservice` first. The
   chart switches to ten-second medians spanning three minutes on either
   side of the estimate. Hover or use arrow keys on the chart to inspect
   each interval. The metric picker also retains the original trigger.
5. Compare the before and after medians, about 0.434 and 19.98 in recorded
   units. The shift score of about 0.992 measures how much of that change
   exceeded the threshold. It is not a probability.
6. Click **E014** to inspect the evidence for checkout CPU. **Reset** clears
   the search and filter. Rows include per-window sample counts and raw
   differences. A missing score appears as a dash.
7. Open **Service map**. Select a service to inspect its configured callers
   and dependencies. The arrows come from the repository's
   [Online Boutique reference configuration](../configs/online_boutique_topology.json).
   A link alone cannot establish that a call occurred in this incident.
   The map only joins scores by exact service name. For example, `redis`
   and `redis-cart` remain distinct.
8. **Export JSON** downloads the selected recording through the current
   clock, including all visible checks, alerts and diagnoses. Rewind to
   15:14 and export again. The A003 diagnosis will be absent.

## Timing and data boundaries

The client loads the catalog and the selected blind replay from the
[API](api.md) once per recording change. It applies one inclusive cutoff
to the chart, rankings, evidence, map scores, alert history and export.
The full recording is available in browser memory. For clients that require
only a prefix over HTTP, use the API's `through_s` query parameter.

Moving the clock follows the latest visible event. When a diagnosis arrives
after a newer alert, the dashboard switches to the alert it explains.
When both events arrive at the same second, playback shows the new alert.
Choose the other alert in history to inspect its diagnosis. The opening
view still selects the first diagnosis with a ranked candidate.

An alert with insufficient follow-up time has no diagnosis. A completed
analysis can also abstain when no metric has a qualifying shift. In both
cases the trigger measurements remain available. A diagnosis can rank a
different service from the one that raised the alert.

With the analysis-only server, the empty catalog triggers a clearly marked
synthetic example through `POST /v1/replay`. API errors display a retry
control. The interface reads no private catalog, evaluation file or
injection schedule. The local API server has no authentication. Keep it on
loopback. The existing API-only Dockerfile does not build the dashboard.

## Reproduce the checks

Run in PowerShell inside RootIQ. The production build type-checks the source
and test files. The React tests use a simulated DOM and synthetic responses.
Python tests cover API routing and the optional static asset mount.

```powershell
npm.cmd --prefix dashboard run build
npm.cmd --prefix dashboard test
.\.venv\Scripts\python.exe -B -m pytest -q tests/test_api.py
```

If the API works but the root page returns 404, build the dashboard and
restart FastAPI from the repository root. To refresh the archive, regenerate
the [development replay](replay.md) and restart the server. The compiled
bundle, installed Node packages and local replay data are ignored by Git.

The [release guide](release.md) covers the combined dashboard and API
container and a standalone HTML walkthrough using synthetic data.
