"""Metric suffix interpretation for the inspected RCAEval metrics schema."""

FAMILIES = ("cpu", "mem", "load", "latency", "error")


def metric_identity(name: str) -> tuple[str, str]:
    """Separate recognized suffixes; preserve unfamiliar identifiers explicitly."""
    component, separator, family = name.rpartition("_")
    if not separator:
        return name, "unknown"
    if family == "workload":
        return component, "load"
    if family.startswith("latency-"):
        percentile = family.removeprefix("latency-")
        if percentile.isdigit() and 0 < int(percentile) < 100:
            return component, "latency"
    return (component, family) if family in FAMILIES else (name, "unknown")
