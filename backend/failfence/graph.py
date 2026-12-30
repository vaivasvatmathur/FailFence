"""Service graph: which services exist, who calls whom, and what evidence supports it."""

import re
from collections.abc import Iterable
from typing import Any, NamedTuple

from pydantic import BaseModel

from failfence.scenario import Scenario

CLIENT = "client"
EXTERNAL_PREFIX = "external:"


class EdgeKey(NamedTuple):
    caller: str
    service: str
    port: int


class Hop(BaseModel):
    """One service contacting another while a request was handled."""

    caller: str
    service: str
    port: int
    offset_ms: float


class RequestTrace(BaseModel):
    scenario_id: str
    request_id: str
    role: str
    method: str
    path: str
    status_code: int | None
    # In order of first contact.
    hops: list[Hop]


class Edge(BaseModel):
    caller: str
    service: str
    port: int
    # Environment variables of the caller that contain this address.
    configured_by: list[str] = []
    # Requests during which this connection was used.
    observed_in: list[str] = []
    # Also used while no request was being handled.
    background: bool = False
    # Scenario files that inject faults into this connection.
    tested_by: list[str] = []


class ServiceGraph(BaseModel):
    entry_points: list[str]
    services: list[str]
    edges: list[Edge]
    traces: list[RequestTrace]

    def untested(self) -> list[Edge]:
        return [edge for edge in self.edges if edge.observed_in and not edge.tested_by]

    def unobserved(self) -> list[Edge]:
        return [edge for edge in self.edges if not edge.observed_in]


def configured_edges(compose: dict[str, Any]) -> dict[EdgeKey, list[str]]:
    """Find service addresses (host:port) in the services' environment variables."""
    services: dict[str, Any] = compose["services"]
    names = "|".join(re.escape(name) for name in sorted(services, key=len, reverse=True))
    address = re.compile(rf"(?<![\w.-])({names}):(\d+)(?!\w)")
    found: dict[EdgeKey, list[str]] = {}
    for caller, definition in services.items():
        for variable, value in (definition.get("environment") or {}).items():
            for service, port in address.findall(str(value or "")):
                if service != caller:
                    found.setdefault(EdgeKey(caller, service, int(port)), []).append(variable)
    return found


def build_graph(
    compose: dict[str, Any],
    scenarios: Iterable[Scenario],
    traces: list[RequestTrace],
    background: set[EdgeKey],
) -> ServiceGraph:
    """Merge declared configuration, observed traffic and test coverage."""
    scenarios = list(scenarios)
    edges: dict[EdgeKey, Edge] = {}

    def edge(key: EdgeKey) -> Edge:
        return edges.setdefault(key, Edge(**key._asdict()))

    for key, variables in configured_edges(compose).items():
        edge(key).configured_by = sorted(variables)
    for trace in traces:
        label = f"{trace.scenario_id}/{trace.request_id}"
        for hop in trace.hops:
            observed = edge(EdgeKey(hop.caller, hop.service, hop.port)).observed_in
            if label not in observed:
                observed.append(label)
    for key in background:
        edge(key).background = True
    for scenario in scenarios:
        dependency = scenario.dependency
        tested = edge(EdgeKey(scenario.caller, dependency.service, dependency.port)).tested_by
        if scenario.source_id not in tested:
            tested.append(scenario.source_id)

    endpoints = {name for key in edges for name in (key.caller, key.service)}
    return ServiceGraph(
        entry_points=sorted({scenario.target.service for scenario in scenarios}),
        services=sorted(set(compose["services"]) | endpoints),
        edges=[edges[key] for key in sorted(edges)],
        traces=traces,
    )


def layers(graph: ServiceGraph) -> list[list[str]]:
    """Group services by their distance from the client. Unreachable ones come last."""
    placed = set(graph.entry_points)
    result = [list(graph.entry_points)]
    while True:
        following = sorted(
            {e.service for e in graph.edges if e.caller in result[-1] and e.service not in placed}
        )
        if not following:
            break
        placed.update(following)
        result.append(following)
    if rest := [service for service in graph.services if service not in placed]:
        result.append(rest)
    return result
