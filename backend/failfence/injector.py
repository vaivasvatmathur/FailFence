"""Fault injector: breaks one target -> dependency edge, and nothing else.

A sidecar joins the target container's network namespace and manages a dedicated
iptables chain there. The host's and the dependency's own networking are untouched.
Counting rules stay in the chain in every phase, which shows whether the target
really tried to use the dependency while handling a request.
"""

import ipaddress
import logging
import re
import subprocess
from types import TracebackType
from typing import Any, Self

from failfence.environment import (
    TargetEnvironmentError,
    TargetStack,
    docker,
    shared_network_address,
)

logger = logging.getLogger(__name__)

INJECTOR_IMAGE = "failfence/injector:dev"
CHAIN = "FAILFENCE"

# $1 = dependency IP, $2 = dependency port. The two rules without a target only count:
# new connections (SYN) and data segments (PSH). Bare ACK/FIN teardown traffic is ignored.
_MONITOR = f"""
iptables -N {CHAIN}
iptables -A {CHAIN} -d "$1" -p tcp --dport "$2" --tcp-flags SYN,ACK,FIN,RST SYN
iptables -A {CHAIN} -d "$1" -p tcp --dport "$2" --tcp-flags PSH PSH
iptables -I OUTPUT 1 -j {CHAIN}
"""
_REJECT_RULE = f'{CHAIN} -d "$1" -p tcp --dport "$2" -j REJECT --reject-with tcp-reset'


def parse_contact_packets(rules: str) -> int:
    """Sum the counters of the count-only rules in `iptables -v -S` output."""
    counters = [
        re.search(r" -c (\d+) \d+", line)
        for line in rules.splitlines()
        if line.startswith(f"-A {CHAIN} ") and " -j " not in line
    ]
    if len(counters) != 2 or None in counters:
        raise TargetEnvironmentError(f"unexpected iptables counters: {rules!r}")
    return sum(int(match.group(1)) for match in counters if match)


class FaultInjector:
    """Context manager owning the sidecar for one target -> dependency edge."""

    def __init__(
        self, stack: TargetStack, target: dict[str, Any], dependency: dict[str, Any], port: int
    ) -> None:
        self._name = f"{stack.project}-injector"
        self._target_id: str = target["Id"]
        self._address = str(ipaddress.IPv4Address(shared_network_address(target, dependency)))
        self._port = str(port)

    def __enter__(self) -> Self:
        docker(
            "run", "--detach", "--rm", "--name", self._name,
            "--network", f"container:{self._target_id}",
            "--cap-drop", "ALL", "--cap-add", "NET_ADMIN", "--cap-add", "NET_RAW",
            "--security-opt", "no-new-privileges",
            INJECTOR_IMAGE,
        )
        try:
            self._script(_MONITOR)
        except BaseException:
            self._remove_sidecar()
            raise
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._remove_sidecar()

    def _remove_sidecar(self) -> None:
        docker("rm", "--force", self._name)

    def _script(self, script: str) -> str:
        return docker("exec", self._name, "sh", "-ec", script, "sh", self._address, self._port)

    def inject(self) -> None:
        self._script(f"iptables -A {_REJECT_RULE}")
        logger.info("fault injected: %s:%s", self._address, self._port)

    def remove(self) -> None:
        self._script(f"iptables -D {_REJECT_RULE}")
        logger.info("fault removed: %s:%s", self._address, self._port)

    def dependency_reachable(self) -> bool:
        """Attempt a TCP connection to the dependency from the target's namespace."""
        try:
            result = subprocess.run(
                ["docker", "exec", self._name, "nc", "-z", "-w", "2", self._address, self._port],
                capture_output=True,
                text=True,
                timeout=30,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise TargetEnvironmentError(f"reachability probe did not run: {exc}") from exc
        # nc exits 1 when it cannot connect; anything else means the probe itself broke.
        if result.returncode not in (0, 1) or "Error response from daemon" in result.stderr:
            raise TargetEnvironmentError(f"reachability probe failed: {result.stderr.strip()}")
        return result.returncode == 0

    def contact_packets(self) -> int:
        return parse_contact_packets(self._script(f"iptables -v -S {CHAIN}"))
