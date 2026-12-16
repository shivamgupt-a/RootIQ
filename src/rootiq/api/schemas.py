"""Public contracts for blind replay data and user-supplied one-second metrics."""

from typing import Annotated, Literal, Self

import pandas as pd
from pydantic import BaseModel, ConfigDict, Field, model_validator

from rootiq.diagnosis import WINDOW
from rootiq.evaluation.re2 import metric_services
from rootiq.replay import SUPPORT

IncidentId = Annotated[str, Field(pattern=r"^inc_[a-f0-9]{32}$")]
AlertId = Annotated[str, Field(pattern=r"^A[0-9]{3,}$", max_length=16)]
Second = Annotated[int, Field(ge=0)]
MetricName = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$")]
Reading = Annotated[float, Field(ge=-1e30, le=1e30)]
Series = Annotated[list[Reading | None], Field(min_length=1, max_length=4201)]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Telemetry(Contract):
    """Send one value per second for each metric. Use null for a missing reading."""

    incident_id: IncidentId
    metrics: dict[MetricName, Series] = Field(min_length=1, max_length=80)

    @model_validator(mode="after")
    def aligned(self) -> Self:
        if len({len(values) for values in self.metrics.values()}) != 1:
            raise ValueError("Metric arrays must have equal lengths.")
        metric_services(self.metrics)
        return self

    def frame(self) -> pd.DataFrame:
        count = len(next(iter(self.metrics.values())))
        # A synthetic origin keeps actual timestamps out of the request contract.
        index = pd.date_range("2000-01-01", periods=count, freq="s", tz="UTC")
        return pd.DataFrame(self.metrics, index=index, dtype=float)


class KnownOnset(Telemetry):
    onset_s: Second

    @model_validator(mode="after")
    def coverage(self) -> Self:
        if self.onset_s < WINDOW or self.onset_s + WINDOW >= len(next(iter(self.metrics.values()))):
            raise ValueError("The known onset needs 180 seconds of coverage on each side.")
        return self


class Service(Contract):
    service: str
    method: Literal["metrics"]
    available_signals: int
    score: float | None
    rank: int | None
    status: Literal["ranked", "within_threshold", "insufficient_samples"]
    evidence_id: str | None


class Evidence(Contract):
    id: str
    metric: str
    service: str
    before_samples: int
    after_samples: int
    before_median: float | None
    after_median: float | None
    reference_scale: float | None
    threshold: float | None
    metric_score: float | None
    scale_policy: str
    status: Literal["above_threshold", "within_threshold", "insufficient_samples"]
    change: float | None
    trend: list[float | None] | None = None


class Suggestion(Contract):
    check: str
    references: list[str]


class Diagnosis(Contract):
    schema_version: Literal[1]
    incident_id: IncidentId
    method: Literal["metrics"]
    window_seconds: int
    trend_bin_seconds: int
    minimum_samples_per_window: int
    outcome: Literal["ranked", "tied", "abstained"]
    leaders: list[str]
    score_gap: float | None
    explanation: str
    references: list[str]
    services: list[Service]
    evidence: list[Evidence]
    next_checks: list[Suggestion]
    limitations: str


class Signal(Contract):
    direction: Literal["up", "down"]
    reference_median: float
    threshold: float
    bin_medians: list[float]


class Alert(Contract):
    kind: Literal["alert"]
    alert_id: AlertId
    second: Second
    estimated_onset_s: Second
    diagnosis_due_s: Second
    signals: dict[str, Signal]


class DiagnosisEvent(Contract):
    kind: Literal["diagnosis"]
    alert_id: AlertId
    second: Second
    result: Diagnosis


class Check(Contract):
    second: Second
    eligible: int
    confirmed: int


class Recording(Contract):
    incident_id: IncidentId
    duration_s: Second
    metrics: int


class Replay(Recording):
    checks: list[Check]
    events: list[Annotated[Alert | DiagnosisEvent, Field(discriminator="kind")]]

    def through(self, second: int) -> Self:
        return self.model_copy(
            update={
                "duration_s": second,
                "checks": [c for c in self.checks if c.second <= second],
                "events": [e for e in self.events if e.second <= second],
            }
        )


class SavedRun(Replay):
    metrics_sha256: str = Field(pattern=r"^[a-f0-9]{64}$", exclude=True)

    @model_validator(mode="after")
    def timeline(self) -> Self:
        if any(
            c.second > self.duration_s or c.confirmed > c.eligible or c.eligible > self.metrics
            for c in self.checks
        ) or any(a.second >= b.second for a, b in zip(self.checks, self.checks[1:])):
            raise ValueError("Invalid replay checks.")
        pending = {}
        seen = set()
        previous = -1
        for event in self.events:
            if not previous <= event.second <= self.duration_s:
                raise ValueError("Events are out of order or beyond the recording.")
            previous = event.second
            if isinstance(event, Alert):
                if (
                    event.alert_id in seen
                    or event.second != event.estimated_onset_s + SUPPORT
                    or event.diagnosis_due_s != event.estimated_onset_s + WINDOW
                ):
                    raise ValueError("Duplicate alert or invalid clock.")
                seen.add(event.alert_id)
                pending[event.alert_id] = event.diagnosis_due_s
            else:
                due = pending.pop(event.alert_id, None)
                if (
                    due is None
                    or event.second < due
                    or event.result.incident_id != self.incident_id
                ):
                    raise ValueError("Unmatched or premature diagnosis.")
        return self


class Protocol(Contract):
    reference_s: int
    bin_s: int
    support_s: int
    cooldown_s: int
    diagnosis_window_s: int
    threshold: float
    minimum_reference_bins: int
    minimum_coverage: float
    relative_floor: float


class Archive(Contract):
    schema_version: Literal[1]
    scope: Literal["development"]
    protocol: Protocol
    runs: list[SavedRun] = Field(min_length=1)


class Health(Contract):
    status: Literal["ok"]
    recordings: int
