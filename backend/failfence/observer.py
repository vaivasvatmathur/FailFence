"""Watches which services each container contacts, using passive packet capture."""

import logging
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager

from failfence.environment import TargetStack
from failfence.graph import EXTERNAL_PREFIX, Hop
from failfence.sidecar import Sidecar

logger = logging.getLogger(__name__)


class StackObserver:
    """One capturing sidecar per service of a stack."""

    def __init__(self, stack: TargetStack) -> None:
        containers = stack.containers()
        self._service_by_address = {
            network["IPAddress"]: service
            for service, details in containers.items()
            for network in details["NetworkSettings"]["Networks"].values()
        }
        # Capturing needs raw sockets only, so the sidecars cannot change any network settings.
        self._sidecars = {
            service: Sidecar(f"{stack.project}-observer-{service}", details["Id"], ("NET_RAW",))
            for service, details in containers.items()
        }
        self._cleanup = ExitStack()

    def __enter__(self) -> "StackObserver":
        with ExitStack() as starting:
            for sidecar in self._sidecars.values():
                sidecar.start()
                starting.callback(sidecar.stop)
            self._cleanup = starting.pop_all()
        return self

    def __exit__(self, *exc_info: object) -> None:
        self._cleanup.close()

    @contextmanager
    def record(self) -> Iterator[list[Hop]]:
        """Collect the contacts made inside the block, ordered by time, into the yielded list."""
        hops: list[Hop] = []
        for sidecar in self._sidecars.values():
            sidecar.call("capture_start")
        try:
            yield hops
        finally:
            seen = [
                (contact["first_seen"], caller, contact)
                for caller, sidecar in self._sidecars.items()
                for contact in sidecar.call("capture_stop")["contacts"]
            ]
            # All containers share the kernel clock, so times are comparable.
            seen.sort(key=lambda item: item[0])
            hops += [
                Hop(
                    caller=caller,
                    service=self._name(contact["address"]),
                    port=contact["port"],
                    offset_ms=round((first_seen - seen[0][0]) * 1000, 1),
                )
                for first_seen, caller, contact in seen
            ]

    def _name(self, address: str) -> str:
        return self._service_by_address.get(address, f"{EXTERNAL_PREFIX}{address}")
