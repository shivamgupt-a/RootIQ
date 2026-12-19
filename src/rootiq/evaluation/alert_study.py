"""Label-free development comparisons. None of these policies change API defaults."""

from dataclasses import dataclass

from rootiq.data.schema import metric_identity
from rootiq.evaluation.re2 import metric_services
from rootiq.replay import BIN, DETECTOR, SUPPORT, _checks, _detect, _prepare, _timeline


@dataclass(frozen=True)
class Policy:
    name: str
    threshold: int = DETECTOR.threshold
    service: str | None = None
    support: int = SUPPORT
    ignore_falling_latency: bool = False
    group_s: int = 0
    keep_down_threshold: bool = False

    def __post_init__(self):
        # Only stricter rules can reuse the baseline's qualifying signals.
        if self.threshold < DETECTOR.threshold or self.support < SUPPORT or self.support % BIN:
            raise ValueError("Require a stricter threshold and whole support bins.")


POLICIES = (
    Policy("Current"),
    Policy("Global 18", threshold=18),
    Policy("Global 24", threshold=24),
    Policy("Global 36", threshold=36),
    Policy("Redis 18", threshold=18, service="redis"),
    Policy("Redis 24", threshold=24, service="redis"),
    Policy("Rising latency only", ignore_falling_latency=True),
    Policy("Confirm 45s", support=45),
    Policy("Group 10m", group_s=600),
    Policy("Confirm 45s + group", support=45, group_s=600),
    Policy("Global 24 + group", threshold=24, group_s=600),
    Policy("Rises 24 + group", threshold=24, keep_down_threshold=True, group_s=600),
)


def filter_checks(rows, policy, services):
    """Filter before transition detection. A stricter threshold can reveal a later alert."""
    for end, eligible, signals in rows:
        kept = {}
        for metric, signal in signals.items():
            if (
                policy.ignore_falling_latency
                and signal["direction"] == "down"
                and metric_identity(metric)[1] == "latency"
            ):
                continue
            applies = policy.service is None or policy.service == services[metric]
            if policy.keep_down_threshold and signal["direction"] == "down":
                applies = False
            if applies and policy.threshold != DETECTOR.threshold:
                threshold = signal["threshold"] * (policy.threshold / DETECTOR.threshold)
                center = signal["reference_median"]
                if min(abs(v - center) for v in signal["bin_medians"]) <= threshold:
                    continue
                signal = {**signal, "threshold": threshold}
            kept[metric] = signal
        yield end, eligible, kept


def group_notifications(alerts, seconds):
    """Retain a notification if any metric and direction pair is new or has expired."""
    if not seconds:
        return alerts
    last_sent = {}
    kept = []
    for alert in alerts:
        now = alert["second"]
        keys = [(m, row["direction"]) for m, row in alert["signals"].items()]
        if any(key not in last_sent or now - last_sent[key] >= seconds for key in keys):
            kept.append(alert)
            last_sent.update(dict.fromkeys(keys, now))
    return kept


def compare(incident_id, metrics):
    """Share rolling statistics by window length and diagnoses by onset within this run."""
    metrics, elapsed, clock, medians = _prepare(incident_id, metrics)
    services = metric_services(metrics)
    windows, diagnoses = {}, {}
    for policy in POLICIES:
        if policy.support not in windows:
            windows[policy.support] = list(_checks(medians, policy.support))
        rows = filter_checks(windows[policy.support], policy, services)
        checks, raw = _detect(rows, policy.support)
        sent = group_notifications(raw, policy.group_s)
        run = _timeline(incident_id, metrics, elapsed, clock, checks, sent, cache=diagnoses)
        yield policy, run, len(raw)
