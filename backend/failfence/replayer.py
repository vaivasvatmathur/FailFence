"""Request replayer: sends identical requests in every phase and records what happened."""

import time
from collections.abc import Sequence
from types import TracebackType
from typing import Self

import httpx

from failfence.injector import FaultInjector
from failfence.models import Observation, Phase
from failfence.scenario import HttpRequest

EXCERPT_LENGTH = 500


class Replayer:
    def __init__(
        self, base_url: str, trial_id: str, canary: str, injector: FaultInjector
    ) -> None:
        self._client = httpx.Client(base_url=base_url, timeout=15, trust_env=False)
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
        status_code, body, error = None, "", None
        try:
            response = self._client.request(
                spec.method,
                spec.path,
                headers={**spec.headers, "X-Request-ID": request_id},
                json=spec.json_body,
            )
            status_code, body = response.status_code, response.text
        except httpx.HTTPError as exc:
            error = repr(exc)
        elapsed_ms = (time.perf_counter() - started) * 1000
        after = self._injector.traffic()
        return Observation(
            request_id=request_id,
            spec_id=spec.id,
            phase=phase,
            status_code=status_code,
            body_excerpt=body[:EXCERPT_LENGTH],
            canary_present=self._canary in body,
            transport_error=error,
            elapsed_ms=round(elapsed_ms, 1),
            dependency_packets=after.contacts - before.contacts,
            dependency_replies=after.replies - before.replies,
        )
