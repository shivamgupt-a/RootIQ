"""Service-level Isolation Forest on completed bins from an incident's past reference."""

from dataclasses import dataclass

import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest

from rootiq.detection.statistical import DetectorConfig, validate_frame


@dataclass
class ForestResult:
    ranking: pd.DataFrame
    confirmed: pd.DataFrame
    strength: pd.DataFrame


class ServiceIsolationForest:
    def __init__(
        self,
        config: DetectorConfig,
        *,
        n_estimators: int,
        reference_quantile: float,
        random_state: int,
    ):
        if not 0 < reference_quantile < 1:
            raise ValueError("The reference quantile must be between zero and one.")
        self.config = config
        self.n_estimators = n_estimators
        self.quantile = reference_quantile
        self.seed = random_state
        self.models = {}
        self.profile = None
        self.reference_end = None

    def fit(self, bins: pd.DataFrame, profile: pd.DataFrame):
        """Use only completed reference bins and the profile fitted on those bins."""
        validate_frame(bins)
        if not profile.index.is_unique or set(bins.columns) != set(profile.index):
            raise ValueError("Reference bins and fitted metric inventory disagree.")
        bins = bins.tz_convert("UTC")
        step = pd.Timedelta(seconds=self.config.bin_seconds)
        if len(bins) < self.config.min_reference_bins or not bins.index.floor(step).equals(
            bins.index
        ):
            raise ValueError("Expected enough completed reference bins on the configured grid.")
        if not bins.count().reindex(profile.index).eq(profile.observed_reference_bins).all():
            raise ValueError("Reference counts disagree with the fitted profile.")
        supported = profile.loc[profile.family.ne("unknown")].copy()
        if supported.empty:
            raise ValueError("No supported metric families are available.")
        models = {}
        for service, group in supported.groupby("component"):
            varying = group.index[group.policy.isin(["MAD", "IQR", "SD_fallback"])]
            if varying.empty:
                continue
            reference = bins[varying].dropna()
            if len(reference) < self.config.min_reference_bins:
                continue
            # Centre before sklearn converts inputs to float32. Small changes in
            # a large counter would otherwise disappear during that conversion.
            x = (reference - group.loc[varying, "center"]) / group.loc[varying, "scale"]
            model = IsolationForest(
                n_estimators=self.n_estimators,
                max_samples=len(x),
                random_state=self.seed,
                contamination="auto",
                n_jobs=1,
            ).fit(x.to_numpy())
            cutoff = float(np.quantile(-model.score_samples(x.to_numpy()), self.quantile))
            models[service] = (varying, model, cutoff)
        self.profile = supported
        self.reference_end = bins.index.max()
        self.models = models
        return self

    def score(self, bins: pd.DataFrame) -> ForestResult:
        if self.profile is None:
            raise ValueError("Fit the forest before scoring.")
        validate_frame(bins)
        bins = bins.tz_convert("UTC")
        if bins.index.min() <= self.reference_end:
            raise ValueError("Monitoring must follow the reference.")
        step = pd.Timedelta(seconds=self.config.bin_seconds)
        if not bins.index.floor(step).equals(bins.index):
            raise ValueError("Monitoring bins must share the reference time grid.")
        grid = pd.date_range(bins.index[0], bins.index[-1], freq=step)
        bins = bins.reindex(index=grid, columns=self.profile.index)
        strength = pd.DataFrame(index=grid)
        confirmed = pd.DataFrame(index=grid)
        rows = []
        for service, group in self.profile.groupby("component", sort=True):
            signal = pd.Series(np.nan, index=grid)
            if service in self.models:
                names, model, cutoff = self.models[service]
                values = bins[names].dropna()
                if not values.empty:
                    x = (values - group.loc[names, "center"]) / group.loc[names, "scale"]
                    relative = -model.score_samples(x.to_numpy()) / cutoff
                    signal.loc[x.index] = np.where(relative > 1.0, relative, 0.0)
            # Trees cannot split constant features. Apply the same bounded
            # changed/unchanged evidence rule used by the statistical detector.
            constants = group.loc[group.policy.eq("constant_reference")]
            if not constants.empty:
                values = bins[constants.index]
                tolerance = 32 * np.finfo(float).eps * constants.center.abs().clip(lower=1)
                changes = (values - constants.center).abs().gt(tolerance).any(axis=1)
                categorical = changes.astype(float).where(values.notna().any(axis=1))
                signal = pd.concat([signal, categorical], axis=1).max(axis=1)
            strength[service] = signal
            flags = (
                signal.ge(1)
                .rolling(self.config.persistence_bins)
                .sum()
                .eq(self.config.persistence_bins)
            )
            confirmed[service] = flags
            first = flags.index[flags][0] if flags.any() else None
            rows.append(
                {
                    "service": service,
                    "score": float(signal[flags].quantile(0.9) * flags.mean())
                    if flags.any()
                    else 0.0,
                    "coverage": float(signal.notna().mean()),
                    "first_confirmation_utc": first.isoformat() if first is not None else None,
                }
            )
        ranked = pd.DataFrame(rows).sort_values(["score", "service"], ascending=[False, True])
        return ForestResult(ranked.reset_index(drop=True), confirmed, strength)
