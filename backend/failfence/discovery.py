"""Dependency discovery: replays every scenario's requests, without faults, and watches."""

import logging
import secrets
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

from failfence.environment import PROJECT_PREFIX, TargetStack, compose_model
from failfence.graph import EdgeKey, RequestTrace, ServiceGraph, build_graph
from failfence.observer import StackObserver
from failfence.replayer import http_client, send_request
from failfence.scenario import HttpRequest, RequestSpec, Scenario, repeated

logger = logging.getLogger(__name__)

# How long to watch an idle stack, to tell background traffic from request handling.
IDLE_SECONDS = 2.0


def discover(
    scenarios: list[Scenario],
    compose_file: Path,
    parallel: int,
    on_scenario: Callable[[], None] = lambda: None,
) -> ServiceGraph:
    """Build the service graph from one fresh stack per scenario file."""
    # The faults of one file share all requests, so one of them is enough.
    distinct = list({scenario.source_id: scenario for scenario in scenarios}.values())

    def observe(scenario: Scenario) -> tuple[list[RequestTrace], set[EdgeKey]]:
        result = _observe(scenario, compose_file)
        on_scenario()
        return result

    with ThreadPoolExecutor(max_workers=parallel) as pool:
        observed = list(pool.map(observe, distinct))
    traces = [trace for scenario_traces, _ in observed for trace in scenario_traces]
    background = {key for _, keys in observed for key in keys}
    return build_graph(compose_model(compose_file), distinct, traces, background)


def _observe(
    scenario: Scenario, compose_file: Path
) -> tuple[list[RequestTrace], set[EdgeKey]]:
    stack = TargetStack(
        compose_file,
        f"{PROJECT_PREFIX}discover-{secrets.token_hex(4)}",
        {**scenario.target.environment, "FAILFENCE_CANARY": "discovery"},
    )
    logger.info("observing %s", scenario.source_id)
    try:
        stack.up()
        base_url = stack.base_url(scenario.target.service, scenario.target.port)
        timeout = scenario.target.response_timeout_seconds
        with StackObserver(stack) as observer, http_client(base_url, timeout) as client:
            with observer.record() as idle:
                time.sleep(IDLE_SECONDS)
            requests: list[HttpRequest] = [
                *repeated(scenario.warmup), *repeated(scenario.setup), *scenario.requests
            ]
            traces = [_trace(scenario, request, observer, client) for request in requests]
    finally:
        stack.down()
    return traces, {EdgeKey(hop.caller, hop.service, hop.port) for hop in idle}


def _trace(
    scenario: Scenario, request: HttpRequest, observer: StackObserver, client: httpx.Client
) -> RequestTrace:
    with observer.record() as hops:
        reply = send_request(client, request, f"discovery-{request.id}")
    return RequestTrace(
        scenario_id=scenario.source_id,
        request_id=request.id,
        role=request.role if isinstance(request, RequestSpec) else "setup",
        method=request.method,
        path=request.path,
        status_code=reply.status_code,
        hops=hops,
    )
