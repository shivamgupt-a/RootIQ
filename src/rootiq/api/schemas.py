"""Public contracts for blind replay data and user-supplied one-second metrics."""

from typing import Annotated, Literal, Self

import pandas as pd
from pydantic import BaseModel, ConfigDict, Field, model_validator

from rootiq.diagnosis import BIN as TREND_BIN
from rootiq.diagnosis import MIN_SAMPLES, WINDOW
from rootiq.evaluation.re2 import metric_services
from rootiq.replay import BIN, COOLDOWN, FIRST_CHECK, SUPPORT, replay_protocol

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
    score: float | None = Field(ge=0, le=1)
    rank: int | None = Field(ge=1)
    status: Literal["ranked", "within_threshold", "insufficient_samples"]
    evidence_id: str | None


class Evidence(Contract):
    id: str
    metric: str
    service: str
    before_samples: int = Field(ge=0, le=WINDOW)
    after_samples: int = Field(ge=0, le=WINDOW)
    before_median: float | None
    after_median: float | None
    reference_scale: float | None
    threshold: float | None = Field(ge=0)
    metric_score: float | None = Field(ge=0, le=1)
    scale_policy: str
    status: Literal["above_threshold", "within_threshold", "insufficient_samples"]
    change: float | None
    trend: list[float | None] | None = None

    @model_validator(mode="after")
    def check_windows(self) -> Self:
        if (self.before_samples == 0) != (self.before_median is None) or (
            (self.after_samples == 0) != (self.after_median is None)
        ):
            raise ValueError("Sample counts disagree with window medians.")
        before, after = self.before_median, self.after_median
        shift = None if before is None or after is None else after - before
        if self.change != shift:
            raise ValueError("Reported change disagrees with window medians.")
        if min(self.before_samples, self.after_samples) < MIN_SAMPLES:
            if self.metric_score is not None or self.threshold is not None:
                raise ValueError("Cannot score a window with insufficient samples.")
            status = "insufficient_samples"
        else:
            if self.threshold is None or self.metric_score is None or shift is None:
                raise ValueError("Missing score or threshold.")
            above = abs(shift) > self.threshold
            if above != (self.metric_score > 0):
                raise ValueError("Score contradicts the threshold.")
            status = "above_threshold" if above else "within_threshold"
        if self.status != status:
            raise ValueError("Metric status disagrees with the window evidence.")
        return self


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

    @model_validator(mode="after")
    def check_ranking(self) -> Self:
        """Check the links the dashboard follows without rerunning the scorer."""
        if (self.window_seconds, self.trend_bin_seconds, self.minimum_samples_per_window) != (
            WINDOW,
            TREND_BIN,
            MIN_SAMPLES,
        ):
            raise ValueError("Unexpected diagnosis settings.")
        sources = {row.id: row for row in self.evidence}
        names = {row.service for row in self.services}
        if len(sources) != len(self.evidence) or len(names) != len(self.services) or not names:
            raise ValueError("Expected distinct service and evidence identifiers.")
        owners = metric_services([row.metric for row in self.evidence])
        if len(owners) != len(self.evidence):
            raise ValueError("Duplicate evidence metric.")
        best = {}
        for row in self.evidence:
            if row.service not in names or row.service != owners[row.metric]:
                raise ValueError("Incorrect evidence service.")
            if row.metric_score is not None:
                best[row.service] = max(row.metric_score, best.get(row.service, 0))

        # With descending scores the final index of each tie is its published rank.
        scores = sorted((score for score in best.values() if score > 0), reverse=True)
        ranks = {score: i for i, score in enumerate(scores, 1)}
        leaders = []
        for i, service in enumerate(self.services):
            score = best.get(service.service)
            if service.available_signals != int(score is not None):
                raise ValueError("Signal count disagrees with metric availability.")
            if service.score != score or service.rank != ranks.get(score):
                raise ValueError("Service ranking disagrees with its metric scores.")
            if not score:
                status = "insufficient_samples" if score is None else "within_threshold"
                if service.status != status or service.evidence_id is not None:
                    raise ValueError("Invalid unranked service.")
                continue
            source = sources.get(service.evidence_id)
            if (
                i >= len(scores)
                or scores[i] != score
                or service.status != "ranked"
                or source is None
                or source.service != service.service
                or source.metric_score != score
                or source.status != "above_threshold"
                or not source.trend
                or len(source.trend) != 2 * WINDOW // TREND_BIN
            ):
                raise ValueError("Invalid service order or supporting evidence.")
            if score == scores[0]:
                leaders.append(service.service)
        outcome = "abstained" if not leaders else "ranked" if len(leaders) == 1 else "tied"
        if self.leaders != leaders or self.outcome != outcome:
            raise ValueError("Diagnosis disagrees with leading services.")
        gap = scores[0] - scores[1] if len(scores) >= 2 else None
        if self.score_gap != gap:
            raise ValueError("Score gap disagrees with the leading scores.")
        # Cite the top two positions, including everyone tied at either position.
        count = ranks[scores[1]] if len(scores) >= 2 else len(scores)
        refs = [service.evidence_id for service in self.services[:count]]
        checks = [[ref] for ref in refs[: len(leaders)]]
        if len(refs) != 1:
            checks.append(refs)  # Comparison, or an uncited coverage check on abstention.
        if self.references != refs or [action.references for action in self.next_checks] != checks:
            raise ValueError("Diagnosis or suggested checks cite incorrect evidence.")
        return self


class Signal(Contract):
    direction: Literal["up", "down"]
    reference_median: float
    threshold: float = Field(gt=0)
    bin_medians: list[float] = Field(min_length=SUPPORT // BIN, max_length=SUPPORT // BIN)

    @model_validator(mode="after")
    def sustained(self) -> Self:
        sign = 1 if self.direction == "up" else -1
        if any(sign * (v - self.reference_median) <= self.threshold for v in self.bin_medians):
            raise ValueError("Trigger bins disagree with the direction or threshold.")
        return self


class Alert(Contract):
    kind: Literal["alert"]
    alert_id: AlertId
    second: Second
    estimated_onset_s: Second
    diagnosis_due_s: Second
    signals: dict[str, Signal] = Field(min_length=1)


class DiagnosisEvent(Contract):
    kind: Literal["diagnosis"]
    alert_id: AlertId
    second: Second
    result: Diagnosis


class Check(Contract):
    second: Second
    eligible: int = Field(ge=0)
    confirmed: int = Field(ge=0)


class Recording(Contract):
    incident_id: IncidentId
    duration_s: Second
    metrics: int = Field(gt=0)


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
            not FIRST_CHECK <= c.second <= self.duration_s
            or c.second % BIN
            or not c.confirmed <= c.eligible <= self.metrics
            for c in self.checks
        ) or any(a.second >= b.second for a, b in zip(self.checks, self.checks[1:])):
            raise ValueError("Invalid replay checks.")
        pending = {}
        seen = set()
        confirmed = {c.second: c.confirmed for c in self.checks}
        last_alert = -COOLDOWN
        previous = -1
        for event in self.events:
            if not previous <= event.second <= self.duration_s:
                raise ValueError("Events are out of order or beyond the recording.")
            previous = event.second
            if isinstance(event, Alert):
                if (
                    event.alert_id in seen
                    or len(event.signals) > confirmed.get(event.second, 0)
                    or event.second - last_alert < COOLDOWN
                    or event.second != event.estimated_onset_s + SUPPORT
                    or event.diagnosis_due_s != event.estimated_onset_s + WINDOW
                ):
                    raise ValueError("Duplicate alert or invalid clock.")
                seen.add(event.alert_id)
                last_alert = event.second
                pending[event.alert_id] = event.diagnosis_due_s
            else:
                due = pending.pop(event.alert_id, None)
                if (
                    due is None
                    or event.second < due
                    or event.result.incident_id != self.incident_id
                ):
                    raise ValueError("Unmatched or premature diagnosis.")
        if any(due <= self.duration_s for due in pending.values()):
            raise ValueError("Missing diagnosis in a completed recording.")
        # Even with only counts, an increase guarantees at least that many fresh signals.
        # A gap resets persistence. A cooldown suppresses alerts but still updates counts.
        alerts = {e.second: len(e.signals) for e in self.events if isinstance(e, Alert)}
        last_alert = -COOLDOWN
        prior = None
        for check in self.checks:
            previous_count = prior.confirmed if prior and check.second == prior.second + BIN else 0
            if check.second - last_alert >= COOLDOWN and (
                check.confirmed - previous_count > alerts.get(check.second, 0)
            ):
                raise ValueError("Missing alert or fresh signals at a confirmed check.")
            if check.second in alerts:
                last_alert = check.second
            prior = check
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

    @model_validator(mode="after")
    def supported(self) -> Self:
        if self.model_dump() != replay_protocol():
            raise ValueError("Unsupported replay protocol.")
        return self


class Archive(Contract):
    schema_version: Literal[1]
    scope: Literal["development"]
    protocol: Protocol
    runs: list[SavedRun] = Field(min_length=1)


class Health(Contract):
    status: Literal["ok"]
    recordings: int
