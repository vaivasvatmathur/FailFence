"""Request replayer: sends identical requests in every phase and records what happened."""

import time
from collections.abc import Sequence
from types import TracebackType
from typing import NamedTuple, Self

import httpx

from failfence.injector import FaultInjector
from failfence.models import Observation, Phase
from failfence.scenario import HttpRequest

EXCERPT_LENGTH = 500


class Reply(NamedTuple):
    status_code: int | None
    body: str
    transport_error: str | None


def http_client(base_url: str, timeout_seconds: int) -> httpx.Client:
    return httpx.Client(base_url=base_url, timeout=timeout_seconds, trust_env=False)


def send_request(client: httpx.Client, spec: HttpRequest, request_id: str) -> Reply:
    try:
        response = client.request(
            spec.method,
            spec.path,
            headers={**spec.headers, "X-Request-ID": request_id},
            json=spec.json_body,
        )
    except httpx.HTTPError as exc:
        return Reply(None, "", repr(exc))
    return Reply(response.status_code, response.text, None)


class Replayer:
    def __init__(
        self,
        base_url: str,
        timeout_seconds: int,
        trial_id: str,
        canary: str,
        injector: FaultInjector,
    ) -> None:
        self._client = http_client(base_url, timeout_seconds)
        self._trial_id = trial_id
        self._canary = canary
        self._injector = injector

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._client.close()

    def send_all(self, requests: Sequence[HttpRequest], phase: Phase) -> list[Observation]:
        # Sequential on purpose: packet counts must be attributable to one request.
        return [self._send(spec, phase) for spec in requests]

    def _send(self, spec: HttpRequest, phase: Phase) -> Observation:
        request_id = f"{self._trial_id}-{phase}-{spec.id}"
        self._injector.discard_delayed_packets()
        before = self._injector.traffic()
        started = time.perf_counter()
        reply = send_request(self._client, spec, request_id)
        elapsed_ms = (time.perf_counter() - started) * 1000
        after = self._injector.traffic()
        return Observation(
            request_id=request_id,
            spec_id=spec.id,
            phase=phase,
            status_code=reply.status_code,
            body_excerpt=reply.body[:EXCERPT_LENGTH],
            canary_present=self._canary in reply.body,
            transport_error=reply.transport_error,
            elapsed_ms=round(elapsed_ms, 1),
            dependency_packets=after.contacts - before.contacts,
            dependency_replies=after.replies - before.replies,
        )
