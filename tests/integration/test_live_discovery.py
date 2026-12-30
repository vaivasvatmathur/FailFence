"""Discovery against real containers."""

from pathlib import Path

import pytest

from failfence.discovery import discover
from failfence.environment import prepare_images, docker, require_local_engine
from failfence.graph import ServiceGraph
from failfence.scenario import load_scenarios

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def graph(compose_file: Path, scenarios_dir: Path) -> ServiceGraph:
    """Deliberately without the revocation scenarios, so one connection is untested."""
    require_local_engine()
    prepare_images(compose_file)
    names = ("auth-outage-fail-closed", "policy-outage-fail-closed", "redis-outage-fail-closed")
    scenarios = [s for name in names for s in load_scenarios(scenarios_dir / f"{name}.yaml")]
    return discover(scenarios, compose_file, parallel=3)


def path_of(graph: ServiceGraph, request_id: str) -> list[tuple[str, str, int]]:
    [trace] = [trace for trace in graph.traces if trace.request_id == request_id]
    return [(hop.caller, hop.service, hop.port) for hop in trace.hops]


API_AUTH = ("documents-api", "auth-service", 9000)
API_POLICY = ("documents-api", "policy-service", 9100)
API_REDIS = ("documents-api", "redis", 6379)
AUTH_REDIS = ("auth-service", "redis", 6379)


def test_requests_are_traced_in_order_across_services(graph):
    assert path_of(graph, "valid-token") == [API_AUTH, AUTH_REDIS]
    assert path_of(graph, "permitted-user") == [API_AUTH, AUTH_REDIS, API_POLICY]
    assert path_of(graph, "link-within-limit") == [API_REDIS]
    # An unknown token is rejected before the revocation list is consulted.
    assert path_of(graph, "forged-token") == [API_AUTH]


def test_exactly_the_real_connections_are_found(graph):
    found = {(edge.caller, edge.service, edge.port) for edge in graph.edges}
    assert found == {API_AUTH, API_POLICY, API_REDIS, AUTH_REDIS}
    assert graph.unobserved() == []


def test_the_untested_indirect_dependency_is_reported(graph):
    assert [(e.caller, e.service, e.port) for e in graph.untested()] == [AUTH_REDIS]


def test_discovery_leaves_nothing_behind(graph):
    assert "failfence-discover-" not in docker("ps", "--all", "--format", "{{.Names}}")
