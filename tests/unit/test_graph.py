"""The graph must keep configuration, observation and test coverage apart."""

import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from failfence.graph import (
    EdgeKey,
    Hop,
    RequestTrace,
    ServiceGraph,
    build_graph,
    configured_edges,
    layers,
)
from failfence.graph_report import render_markdown, render_svg
from failfence.scenario import load_scenarios

COMPOSE = {
    "services": {
        "documents-api": {
            "environment": {
                "AUTH_URL": "http://auth-service:9000",
                "CACHE_URL": "redis://redis:6379/0",
                "SELF": "http://documents-api:8000",
                "LEGACY": "http://old-auth-service:9000",
                "UNSET": None,
            }
        },
        "auth-service": {"environment": {"REDIS_URL": "redis://user:pw@redis:6379/1"}},
        "redis": {},
        "mailer": {"environment": {"SPOOL": "redis:6379"}},
    }
}
API_AUTH = EdgeKey("documents-api", "auth-service", 9000)
API_REDIS = EdgeKey("documents-api", "redis", 6379)
AUTH_REDIS = EdgeKey("auth-service", "redis", 6379)
MAILER_REDIS = EdgeKey("mailer", "redis", 6379)


def trace(*edges: EdgeKey, request: str = "r1") -> RequestTrace:
    return RequestTrace(
        scenario_id="s", request_id=request, role="probe", method="GET", path="/",
        status_code=200, hops=[Hop(**edge._asdict(), offset_ms=0) for edge in edges],
    )


@pytest.fixture
def graph(scenarios_dir: Path) -> ServiceGraph:
    scenarios = load_scenarios(scenarios_dir / "auth-outage-fail-open.yaml")
    external = EdgeKey("auth-service", "external:10.9.9.9", 443)
    traces = [trace(API_AUTH, AUTH_REDIS), trace(API_AUTH, external, request="r2")]
    return build_graph(COMPOSE, scenarios, traces, background={MAILER_REDIS})


def find(graph: ServiceGraph, key: EdgeKey):
    [edge] = [e for e in graph.edges if (e.caller, e.service, e.port) == key]
    return edge


def test_configured_edges_match_whole_service_names():
    assert configured_edges(COMPOSE) == {
        API_AUTH: ["AUTH_URL"],  # not LEGACY, whose host only ends in the same name
        API_REDIS: ["CACHE_URL"],
        AUTH_REDIS: ["REDIS_URL"],
        MAILER_REDIS: ["SPOOL"],
    }


def test_evidence_is_merged_per_connection(graph):
    direct = find(graph, API_AUTH)
    assert direct.configured_by == ["AUTH_URL"]
    assert direct.observed_in == ["s/r1", "s/r2"]
    assert direct.tested_by == ["auth-outage-fail-open"]
    assert find(graph, MAILER_REDIS).background


def test_gaps_are_reported(graph):
    untested = {(edge.caller, edge.service) for edge in graph.untested()}
    assert untested == {("auth-service", "redis"), ("auth-service", "external:10.9.9.9")}
    unobserved = {(edge.caller, edge.service) for edge in graph.unobserved()}
    assert unobserved == {("documents-api", "redis"), ("mailer", "redis")}


def test_layers_follow_distance_from_the_client(graph):
    assert layers(graph) == [
        ["documents-api"], ["auth-service", "redis"], ["external:10.9.9.9"], ["mailer"]
    ]


def test_layers_terminate_on_cycles(graph):
    back = {"caller": "redis", "service": "documents-api"}
    graph.edges.append(graph.edges[0].model_copy(update=back))
    assert sum(layers(graph), []).count("documents-api") == 1


def test_svg_is_well_formed_and_nothing_leaves_the_canvas(graph):
    svg = render_svg(graph)
    root = ET.fromstring(svg)
    width, height = float(root.attrib["width"]), float(root.attrib["height"])
    space = "{http://www.w3.org/2000/svg}"
    texts = root.findall(f"{space}text")
    assert {"client", "mailer", "external:10.9.9.9"} <= {text.text for text in texts}
    for text in texts:
        assert 0 < float(text.attrib["x"]) < width and 0 < float(text.attrib["y"]) < height
    for box in root.findall(f"{space}rect"):
        assert float(box.attrib.get("x", 0)) + float(box.attrib["width"]) <= width


def test_svg_escapes_names(graph):
    graph.services.append("<script>")
    ET.fromstring(render_svg(graph))
    assert "<script>" not in render_svg(graph)


def test_markdown_shows_gaps(graph):
    report = render_markdown(graph)
    assert "| auth-service | redis:6379 | REDIS_URL | 1 requests | **none** |" in report
    assert "| documents-api | redis:6379 | CACHE_URL | **never** | **none** |" in report
