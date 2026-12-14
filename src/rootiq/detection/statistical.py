"""A reproducible statistical reference detector with causal bin completion.

This module accepts numeric telemetry only. It reads no files, labels, incident
names, or injection metadata. Completed bins reduce repeated-row counting; they
do not prove measurements are independent or newly collected.
"""

from dataclasses import asdict, dataclass

import numpy as np
import pandas as pd

from rootiq.data.schema import metric_identity
from rootiq.preprocessing.statistics import reference_scale


@dataclass(frozen=True)
class DetectorConfig:
    bin_seconds: int = 5
    threshold: float = 5.0
    persistence_bins: int = 3
    min_reference_bins: int = 24
    min_bin_coverage: float = 0.8
    severity_cap: float = 100.0

    def __post_init__(self):
        for name in ("bin_seconds", "persistence_bins", "min_reference_bins"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"{name} must be a positive integer.")
        if not 0 < self.min_bin_coverage <= 1:
            raise ValueError("min_bin_coverage must be in (0, 1].")
        if not np.isfinite(self.threshold) or self.threshold <= 0:
            raise ValueError("threshold must be finite and positive.")
        if not np.isfinite(self.severity_cap) or self.severity_cap < self.threshold:
            raise ValueError("severity_cap must be finite and at least the threshold.")


@dataclass
class DetectionResult:
    metric_evidence: pd.DataFrame
    scores: pd.DataFrame
    confirmed: pd.DataFrame
    bin_values: pd.DataFrame
    unknown_metrics: list[str]


def validate_frame(frame: pd.DataFrame) -> None:
    if frame.empty or not len(frame.columns):
        raise ValueError("Nonempty telemetry is required.")
    if not isinstance(frame.index, pd.DatetimeIndex) or frame.index.tz is None:
        raise ValueError("A timezone-aware DatetimeIndex is required.")
    if frame.index.hasnans or not frame.index.is_unique or not frame.index.is_monotonic_increasing:
        raise ValueError("Times must be unique, nonmissing, and sorted.")
    if not frame.columns.is_unique or not all(isinstance(c, str) and c for c in frame.columns):
        raise ValueError("Metric names must be unique nonempty strings.")
    for name in frame:
        if not pd.api.types.is_numeric_dtype(frame[name]) or pd.api.types.is_bool_dtype(
            frame[name]
        ):
            raise ValueError(f"Metric {name!r} must be numeric.")
    if np.isinf(frame.to_numpy(dtype=float, na_value=np.nan)).any():
        raise ValueError("Infinite measurements are unsupported.")


class StatisticalDetector:
    """Reference-fitted robust deviations with explicit missing/constant policies."""

    def __init__(self, config: DetectorConfig | None = None):
        self.config = config or DetectorConfig()
        self.reference: pd.DataFrame | None = None
        self.reference_end: pd.Timestamp | None = None
        self.cadence_seconds: float | None = None

    def completed_bins(self, frame: pd.DataFrame, cutoff: pd.Timestamp) -> pd.DataFrame:
        """Apply the fitted reference cadence and coverage rule to a UTC window."""
        if self.cadence_seconds is None:
            raise ValueError("Fit the reference cadence before binning telemetry.")
        return self._aggregate(frame, cutoff, self.cadence_seconds)

    def _aggregate(
        self, frame: pd.DataFrame, cutoff: pd.Timestamp, cadence_seconds: float
    ) -> pd.DataFrame:
        rule = f"{self.config.bin_seconds}s"
        grouped = frame.resample(rule, origin="epoch", closed="left", label="right")
        # Nullable integer/float columns return pd.NA for empty bins. Convert
        # to numeric NaNs so threshold comparisons never produce unknown booleans.
        values, counts = grouped.median().astype(float), grouped.count()
        expected = max(1.0, self.config.bin_seconds / cadence_seconds)
        values = values.where(counts / expected >= self.config.min_bin_coverage)
        starts = values.index - pd.Timedelta(seconds=self.config.bin_seconds)
        # A bin is available only at its right boundary. No incomplete last bin
        # or partial first bin can introduce future observations into a prefix.
        return values.loc[(starts >= frame.index.min()) & (values.index <= cutoff)]

    def fit(self, reference: pd.DataFrame) -> "StatisticalDetector":
        validate_frame(reference)
        reference = reference.tz_convert("UTC")
        intervals = reference.index.to_series().diff().dt.total_seconds().dropna()
        if intervals.empty:
            raise ValueError("Reference telemetry needs multiple timestamps.")
        cadence_seconds = float(intervals.median())
        reference_end = reference.index.max()
        binned = self._aggregate(reference, reference_end, cadence_seconds)
        if len(binned) < self.config.min_reference_bins:
            raise ValueError("Not enough completed reference bins.")
        records = []
        for name in sorted(reference.columns):
            observed = binned[name].dropna()
            scale, policy = reference_scale(observed)
            if len(observed) < self.config.min_reference_bins:
                policy, scale = "insufficient_reference", np.nan
            center = float(observed.median()) if len(observed) else np.nan
            component, family = metric_identity(name)
            if family == "unknown":
                policy = "unsupported_metric"
            records.append(
                {
                    "metric": name,
                    "component": component,
                    "family": family,
                    "center": center,
                    "scale": scale,
                    "policy": policy,
                    "observed_reference_bins": len(observed),
                }
            )
        profile = pd.DataFrame(records).set_index("metric")
        if profile.family.eq("unknown").all():
            raise ValueError("No supported RCAEval metric families are available.")
        self.reference = profile
        self.reference_end = reference_end
        self.cadence_seconds = cadence_seconds
        return self

    def score(
        self, observations: pd.DataFrame, *, cutoff: pd.Timestamp | None = None
    ) -> DetectionResult:
        if self.reference is None:
            raise ValueError("Fit the detector before scoring.")
        if not isinstance(observations.index, pd.DatetimeIndex) or observations.index.tz is None:
            raise ValueError("A timezone-aware DatetimeIndex is required.")
        if observations.index.hasnans:
            raise ValueError("Monitoring timestamps must be nonmissing.")
        if cutoff is None:
            cutoff = observations.index.max()
        cutoff = pd.Timestamp(cutoff)
        if cutoff.tzinfo is None:
            raise ValueError("The observation cutoff must include a timezone.")
        observations = observations.loc[observations.index <= cutoff]
        validate_frame(observations)
        observations = observations.tz_convert("UTC")
        cutoff = cutoff.tz_convert("UTC")
        if observations.index.min() <= self.reference_end:
            raise ValueError("Monitoring observations must follow the fitted reference.")
        unknown = sorted(set(observations.columns) - set(self.reference.index))
        aligned = observations.reindex(columns=self.reference.index)
        binned = self.completed_bins(aligned, min(cutoff, observations.index.max()))
        if binned.empty:
            raise ValueError("No completed monitoring bins are available.")
        scores = pd.DataFrame(np.nan, index=binned.index, columns=binned.columns)
        confirmed = pd.DataFrame(False, index=binned.index, columns=binned.columns)
        records = []
        for name, baseline in self.reference.iterrows():
            values = binned[name]
            valid = values.notna()
            if baseline.policy in {"insufficient_reference", "unsupported_metric"}:
                valid[:] = False
            if baseline.policy == "constant_reference":
                tolerance = 32 * np.finfo(float).eps * max(1.0, abs(baseline.center))
                changed = (values - baseline.center).abs() > tolerance
                # A bounded categorical change is kept separate from robust z.
                metric_scores = pd.Series(
                    np.where(changed, self.config.threshold, 0.0), index=values.index
                ).where(valid)
                evidence_type = "constant_reference_change"
            else:
                metric_scores = ((values - baseline.center).abs() / baseline.scale).where(valid)
                metric_scores = metric_scores.clip(upper=self.config.severity_cap)
                evidence_type = "robust_deviation"
            scores[name] = metric_scores
            exceeds = metric_scores.ge(self.config.threshold) & valid
            persistent = (
                exceeds.rolling(
                    self.config.persistence_bins, min_periods=self.config.persistence_bins
                )
                .sum()
                .eq(self.config.persistence_bins)
            )
            confirmed[name] = persistent
            timestamps = persistent.index[persistent]
            observed_bins = int(valid.sum())
            confirmed_bins = int(persistent.sum())
            fraction = confirmed_bins / len(binned)
            strength = float(metric_scores.loc[persistent].quantile(0.9)) if confirmed_bins else 0.0
            first = timestamps[0] if len(timestamps) else None
            records.append(
                {
                    "metric": name,
                    "component": baseline.component,
                    "family": baseline.family,
                    "reference_center": baseline.center,
                    "reference_scale": baseline.scale,
                    "reference_policy": baseline.policy,
                    "evidence_type": evidence_type,
                    "monitor_bins": len(binned),
                    "observed_bins": observed_bins,
                    "coverage": observed_bins / len(binned),
                    "confirmed_bins": confirmed_bins,
                    "confirmed_fraction": fraction,
                    "confirmed_strength_p90": strength,
                    "metric_score": strength * fraction,
                    "first_confirmation_utc": first.isoformat() if first is not None else None,
                    "support_start_utc": (
                        (
                            first
                            - pd.Timedelta(
                                seconds=self.config.bin_seconds * self.config.persistence_bins
                            )
                        ).isoformat()
                        if first is not None
                        else None
                    ),
                    "status": (
                        baseline.policy
                        if baseline.policy in {"insufficient_reference", "unsupported_metric"}
                        else "unavailable"
                        if not observed_bins
                        else "observed"
                    ),
                }
            )
        return DetectionResult(
            pd.DataFrame(records).set_index("metric"), scores, confirmed, binned, unknown
        )

    def to_state(self) -> dict:
        if self.reference is None:
            raise ValueError("Fit the detector before exporting.")
        records = json_safe_records(self.reference.reset_index())
        return {
            "schema_version": 1,
            "config": asdict(self.config),
            "reference_end": self.reference_end.isoformat(),
            "cadence_seconds": self.cadence_seconds,
            "reference_metrics": records,
        }

    @classmethod
    def from_state(cls, state: dict) -> "StatisticalDetector":
        if state["schema_version"] != 1:
            raise ValueError("Unsupported detector state version.")
        model = cls(DetectorConfig(**state["config"]))
        model.reference_end = pd.Timestamp(state["reference_end"])
        model.cadence_seconds = float(state["cadence_seconds"])
        if (
            model.reference_end.tzinfo is None
            or not np.isfinite(model.cadence_seconds)
            or model.cadence_seconds <= 0
        ):
            raise ValueError("Invalid reference timestamp or cadence.")
        model.reference = pd.DataFrame(state["reference_metrics"]).set_index("metric")
        model.reference[["center", "scale"]] = model.reference[["center", "scale"]].astype(float)
        if not model.reference.index.is_unique:
            raise ValueError("Duplicate fitted metric names.")
        for name, row in model.reference.iterrows():
            if (row.component, row.family) != metric_identity(name):
                raise ValueError("Saved metric identity disagrees with its name.")
            if row.policy in {"insufficient_reference", "unsupported_metric"}:
                continue
            if (
                not np.isfinite(row.center)
                or row.observed_reference_bins < model.config.min_reference_bins
            ):
                raise ValueError("Invalid fitted metric reference.")
            if row.policy == "constant_reference":
                if pd.notna(row.scale):
                    raise ValueError("A constant reference must be unscaled.")
            elif row.policy not in {"MAD", "IQR", "SD_fallback"} or not (
                np.isfinite(row.scale) and row.scale > 0
            ):
                raise ValueError("Invalid fitted metric scale or policy.")
        return model


def json_safe_records(frame: pd.DataFrame) -> list[dict]:
    """Convert missing scalar reference values to standard JSON null."""
    return [
        {key: None if pd.isna(value) else value for key, value in row.items()}
        for row in frame.to_dict(orient="records")
    ]
