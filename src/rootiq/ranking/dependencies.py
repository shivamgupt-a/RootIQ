"""Rank services with bounded support from configured calls and observed timing."""

from dataclasses import dataclass
from math import isfinite

import pandas as pd

from rootiq.detection.statistical import DetectionResult
from rootiq.ranking.baselines import rank_services


@dataclass(frozen=True)
class DependencyEdge:
    caller: str
    callee: str
    setting: str
    line: int


@dataclass(frozen=True)
class DependencyGraph:
    source_url: str
    edges: tuple[DependencyEdge, ...]
    max_lag_seconds: float
    support_weight: float

    @classmethod
    def from_config(cls, config: dict) -> "DependencyGraph":
        if config["schema_version"] != 1 or config["source_type"] != "reference_deployment":
            raise ValueError("Unsupported dependency graph schema.")
        graph = cls(
            source_url=config["source_url"],
            edges=tuple(DependencyEdge(**edge) for edge in config["edges"]),
            max_lag_seconds=config["max_lag_seconds"],
            support_weight=config["support_weight"],
        )
        if not isfinite(graph.max_lag_seconds) or graph.max_lag_seconds <= 0:
            raise ValueError("Dependency lag must be finite and positive.")
        if not 0 <= graph.support_weight <= 1:
            raise ValueError("Dependency support weight must be between zero and one.")
        pairs = {(edge.caller, edge.callee) for edge in graph.edges}
        if len(pairs) != len(graph.edges) or any(a == b or not a or not b for a, b in pairs):
            raise ValueError("Dependency edges must be unique calls between named components.")
        return graph

    @property
    def nodes(self) -> set[str]:
        return {name for edge in self.edges for name in (edge.caller, edge.callee)}


def rank_with_dependencies(
    result: DetectionResult, graph: DependencyGraph
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Use only first confirmations from the supplied detector result."""
    ranking = rank_services(result).set_index("service")
    ranking["base_score"] = ranking.score
    ranking["dependency_support"] = 0.0
    ranking["supporting_caller"] = None
    metrics = result.metric_evidence
    confirmed = metrics.loc[metrics.first_confirmation_utc.notna()].reset_index()
    confirmed = confirmed.sort_values(
        ["first_confirmation_utc", "metric_score", "metric"], ascending=[True, False, True]
    )
    earliest = confirmed.drop_duplicates("component").set_index("component")
    symptoms = confirmed.loc[confirmed.family.isin(["latency", "error"])]
    symptoms = symptoms.drop_duplicates("component").set_index("component")

    records = []
    for edge in sorted(graph.edges, key=lambda edge: (edge.caller, edge.callee)):
        caller, callee = edge.caller, edge.callee
        lag, support, symptom_time, callee_time, symptom, local_metric = (
            None,
            0.0,
            None,
            None,
            None,
            None,
        )
        if caller not in ranking.index or callee not in ranking.index:
            status = "endpoint_not_in_telemetry"
        elif (
            ranking.at[caller, "status"] == "unavailable"
            or ranking.at[callee, "status"] == "unavailable"
        ):
            status = "endpoint_unavailable"
        elif callee not in earliest.index:
            status = "no_callee_confirmation"
        elif caller not in symptoms.index:
            status = "no_caller_latency_or_error_confirmation"
        else:
            callee_time = earliest.at[callee, "first_confirmation_utc"]
            local_metric = earliest.at[callee, "metric"]
            symptom_time = symptoms.at[caller, "first_confirmation_utc"]
            symptom = symptoms.at[caller, "metric"]
            lag = (pd.Timestamp(symptom_time) - pd.Timestamp(callee_time)).total_seconds()
            if lag <= 0:
                status = "same_bin" if lag == 0 else "caller_confirmed_first"
            elif lag > graph.max_lag_seconds:
                status = "lag_exceeds_limit"
            else:
                status = "supports_callee"
                support = graph.support_weight * min(
                    ranking.at[callee, "base_score"], symptoms.at[caller, "metric_score"]
                )
                if support > ranking.at[callee, "dependency_support"]:
                    ranking.at[callee, "dependency_support"] = support
                    ranking.at[callee, "supporting_caller"] = caller
        records.append(
            {
                "caller": caller,
                "callee": callee,
                "status": status,
                "callee_metric": local_metric,
                "callee_confirmation_utc": callee_time,
                "caller_symptom": symptom,
                "caller_confirmation_utc": symptom_time,
                "lag_seconds": lag,
                "support": support,
                "source": f"{graph.source_url}#L{edge.line}",
            }
        )

    ranking = ranking.drop(columns="rank").reset_index()
    ranking["score"] = ranking.base_score + ranking.dependency_support
    ranking = ranking.sort_values(["score", "service"], ascending=[False, True]).reset_index(
        drop=True
    )
    ranking.insert(0, "rank", range(1, len(ranking) + 1))
    return ranking, pd.DataFrame(records)
