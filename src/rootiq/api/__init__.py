"""Local REST interface for recorded and caller-supplied blind telemetry."""

from pathlib import Path
from threading import BoundedSemaphore
from typing import Annotated

from fastapi import Body, Depends, FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError

from rootiq.diagnosis import diagnose
from rootiq.replay import replay

from .schemas import (
    Alert,
    AlertId,
    Archive,
    Diagnosis,
    DiagnosisEvent,
    Health,
    IncidentId,
    KnownOnset,
    Recording,
    Replay,
    Service,
    Telemetry,
)

DEFAULT_ARCHIVE = Path("reports/generated/replay/replay.json")
DASHBOARD = Path("dashboard/dist")
MAX_BODY = 8 * 1024 * 1024
EXAMPLE = {"incident_id": "inc_" + "0" * 32, "metrics": {"cart_cpu": [1] * 240 + [5] * 181}}


def _read_archive(path):
    if path is None:
        return {}
    if path.is_symlink():
        raise ValueError("Expected a regular replay archive.")
    try:
        archive = Archive.model_validate_json(path.read_bytes())
    except (OSError, ValidationError):
        raise ValueError(
            "Cannot load the replay archive. Regenerate it with run_replay.py."
        ) from None
    runs = {r.incident_id: r for r in archive.runs}
    if len(runs) != len(archive.runs):
        raise ValueError("Duplicate replay IDs.")
    return runs


def analysis_app() -> FastAPI:
    """Start the two analysis endpoints with no archive or dataset required."""
    return create_app(None)


def create_app(replay_file: Path | None = DEFAULT_ARCHIVE) -> FastAPI:
    """Read one trusted snapshot at startup. Pass None for an analysis-only server."""
    runs = _read_archive(replay_file)
    capacity = BoundedSemaphore(2)
    app = FastAPI(
        title="RootIQ",
        version="1.0.0",
        description="Replay development recordings or analyze one-second metrics in memory. "
        "All times are elapsed seconds. Rankings are hypotheses.",
    )

    @app.middleware("http")
    async def limit_uploads(request: Request, call_next):
        if request.method == "POST":
            size = request.headers.get("content-length", "")
            if not size.isdecimal() or "transfer-encoding" in request.headers:
                return JSONResponse({"detail": "Send JSON with a Content-Length."}, status_code=411)
            if len(size) > 10 or int(size) > MAX_BODY:
                return JSONResponse({"detail": "Request exceeds 8 MiB."}, status_code=413)
        return await call_next(request)

    @app.exception_handler(RequestValidationError)
    async def invalid_input(request: Request, exc: RequestValidationError):
        # Avoid echoing telemetry, private labels or file names in validation errors.
        issues = []
        for error in exc.errors()[:5]:
            location = error["loc"]
            field = location[1] if len(location) > 1 else ""
            if field not in {"incident_id", "alert_id", "metrics", "onset_s", "through_s"}:
                field = location[0]
            issues.append({"field": field, "type": error["type"]})
        return JSONResponse({"detail": "Invalid request.", "issues": issues}, status_code=422)

    @app.get("/health", tags=["Status"])
    async def health() -> Health:
        return Health(status="ok", recordings=len(runs))

    @app.get("/v1/recordings", tags=["Recordings"])
    async def recordings() -> list[Recording]:
        """List available IDs and durations without disclosing future events."""
        return [
            Recording(incident_id=r.incident_id, duration_s=r.duration_s, metrics=r.metrics)
            for r in runs.values()
        ]

    async def snapshot(
        request: Request,
        incident_id: IncidentId,
        through_s: Annotated[
            int | None,
            Query(
                ge=0, description="Inclusive playback clock. Omit to view the complete recording."
            ),
        ] = None,
    ) -> Replay:
        # A misspelled clock must not silently return the entire timeline.
        if (
            set(request.query_params) - {"through_s"}
            or len(request.query_params.getlist("through_s")) > 1
        ):
            raise HTTPException(422, "Use only one through_s playback clock.")
        run = runs.get(incident_id)
        if run is None:
            raise HTTPException(404, "Recording not found.")
        if through_s is None:
            return run
        if through_s > run.duration_s:
            raise HTTPException(422, "Clock exceeds the recording duration.")
        return run.through(through_s)

    prefix = "/v1/recordings/{incident_id}"

    @app.get(prefix + "/replay", tags=["Recordings"], response_model_exclude_unset=True)
    async def timeline(run: Annotated[Replay, Depends(snapshot)]) -> Replay:
        """Return completed checks, alerts and diagnoses at the requested clock."""
        return run

    @app.get(prefix + "/alerts", tags=["Recordings"])
    async def alerts(run: Annotated[Replay, Depends(snapshot)]) -> list[Alert]:
        """List visible alerts with triggering metric values and thresholds."""
        return [e for e in run.events if isinstance(e, Alert)]

    alert_path = prefix + "/alerts/{alert_id}"
    unavailable = {
        404: {"description": "Unknown or unseen alert"},
        409: {"description": "No diagnosis available at this clock"},
    }

    @app.get(
        alert_path + "/diagnosis",
        tags=["Recordings"],
        responses=unavailable,
        response_model_exclude_unset=True,
    )
    async def diagnosis(
        alert_id: AlertId, run: Annotated[Replay, Depends(snapshot)]
    ) -> DiagnosisEvent:
        """Inspect ranked services, evidence and next checks for one alert."""
        matches = [e for e in run.events if e.alert_id == alert_id]
        if not matches:
            raise HTTPException(404, "Alert not found.")
        for event in matches:
            if isinstance(event, DiagnosisEvent):
                return event
        raise HTTPException(409, "No diagnosis available at this playback time.")

    @app.get(alert_path + "/rankings", tags=["Recordings"], responses=unavailable)
    async def rankings(event: Annotated[DiagnosisEvent, Depends(diagnosis)]) -> list[Service]:
        """List service scores and evidence references without the full evidence table."""
        return event.result.services

    def analyze(body, function):
        if not capacity.acquire(blocking=False):
            raise HTTPException(503, "Both analysis slots are busy.", headers={"Retry-After": "1"})
        try:
            return function(body, body.frame())
        finally:
            capacity.release()

    @app.post("/v1/replay", tags=["Analysis"], response_model_exclude_unset=True)
    def analyze_replay(
        body: Annotated[
            Telemetry,
            Body(
                openapi_examples={
                    "shift": {"summary": "Detect a sustained CPU increase", "value": EXAMPLE}
                }
            ),
        ],
    ) -> Replay:
        """Automatically detect shifts in the submitted prefix. No onset or labels required."""
        return analyze(body, lambda data, frame: replay(data.incident_id, frame))

    @app.post("/v1/diagnose", tags=["Analysis"], response_model_exclude_unset=True)
    def analyze_known_onset(
        body: Annotated[
            KnownOnset,
            Body(
                openapi_examples={
                    "known": {
                        "summary": "Compare windows around second 240",
                        "value": {**EXAMPLE, "onset_s": 240},
                    }
                }
            ),
        ],
    ) -> Diagnosis:
        """Rank services around a caller-specified onset. Supply 180 seconds on each side."""
        return analyze(
            body, lambda data, frame: diagnose(data.incident_id, frame, frame.index[data.onset_s])
        )

    if (DASHBOARD / "index.html").is_file() and (DASHBOARD / "assets").is_dir():
        # Keep the recording archive, private inputs and source tree outside the web root.
        app.mount("/assets", StaticFiles(directory=DASHBOARD / "assets"), name="assets")

        @app.get("/", include_in_schema=False)
        async def dashboard():
            return FileResponse(DASHBOARD / "index.html", headers={"Cache-Control": "no-cache"})

    return app
