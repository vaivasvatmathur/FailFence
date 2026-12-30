"""Breaks the connection from the target to one dependency, and nothing else.

A sidecar joins the target container's network namespace. It manages dedicated
iptables chains and, for latency and packet loss, a tc queue that only receives
packets addressed to the dependency. The host's and the dependency's own
networking are untouched.

Counting rules stay in place in every phase. They show whether the target tried
to use the dependency while handling a request, and whether it got an answer.
"""

import ipaddress
import json
import logging
import re
import time
from types import TracebackType
from typing import Any, NamedTuple, Self

from failfence.environment import TargetEnvironmentError, TargetStack, shared_network_address
from failfence.models import ConnectionProbe
from failfence.scenario import Fault
from failfence.sidecar import Sidecar

logger = logging.getLogger(__name__)

PROBE_TIMEOUT_SECONDS = 2.0
# Linux may delay a TCP acknowledgement by up to 200 ms. If a fault blocked a pending one, the
# dependency would resend its last baseline reply, which would then look like an answer
# during the fault.
ACK_SETTLE_SECONDS = 0.25
OUT_CHAIN = "FAILFENCE_OUT"
IN_CHAIN = "FAILFENCE_IN"

# In all scripts: $1 = dependency IP, $2 = dependency port, $3 = fault setting, $4 = seed.
#
# Outgoing contact means a new connection (SYN) or data (PSH). --socket-exists ignores
# retransmissions from sockets the target has already closed, which would otherwise be
# attributed to the next request.
_MONITOR = f"""
iptables -N {OUT_CHAIN}
iptables -N {IN_CHAIN}
iptables -A {OUT_CHAIN} -d "$1" -p tcp --dport "$2" --tcp-flags SYN,ACK,FIN,RST SYN
iptables -A {OUT_CHAIN} -d "$1" -p tcp --dport "$2" --tcp-flags PSH PSH -m owner --socket-exists
iptables -A {IN_CHAIN} -s "$1" -p tcp --sport "$2" --tcp-flags PSH PSH
iptables -I OUTPUT 1 -j {OUT_CHAIN}
iptables -I INPUT 1 -j {IN_CHAIN}
"""

_BLOCK = {
    "reject": f'iptables -A {OUT_CHAIN} -d "$1" -p tcp --dport "$2" '
    "-j REJECT --reject-with tcp-reset",
    "timeout": f'iptables -A {OUT_CHAIN} -d "$1" -p tcp --dport "$2" -j DROP',
}

_DEVICE = """device=$(ip -o route get "$1" | sed -n 's/.* dev \\([^ ]*\\).*/\\1/p')\n"""
# Band 4 of the prio queue is unused by default, so only filtered packets reach netem.
_SHAPE = (
    _DEVICE
    + """
tc qdisc add dev "$device" root handle 1: prio bands 4
tc qdisc add dev "$device" parent 1:4 handle 40: netem {netem}
tc filter add dev "$device" parent 1: protocol ip prio 1 u32 \
  match ip dst "$1/32" match ip dport "$2" 0xffff flowid 1:4
"""
)
_NETEM = {
    "latency": 'delay "${3}ms"',
    "packet_loss": 'loss random "$3%" seed "$4"',
}

_REMOVE = (
    _DEVICE
    + f"""
if tc qdisc show dev "$device" | grep -q netem; then tc qdisc del dev "$device" root; fi
for target in REJECT DROP; do
  rule=$(iptables -S {OUT_CHAIN} | grep -e "-j $target" | sed 's/^-A/-D/' || true)
  if [ -n "$rule" ]; then iptables $rule; fi
done
"""
)
_ACTIVE_FAULTS = (
    _DEVICE
    + f"""
iptables -S {OUT_CHAIN} | grep -e ' -j ' || true
tc qdisc show dev "$device" | grep netem || true
"""
)


class Traffic(NamedTuple):
    contacts: int
    replies: int


def parse_traffic(rules: str) -> Traffic:
    """Read the count-only rules from `iptables -v -S` output."""
    counts: dict[str, list[int]] = {OUT_CHAIN: [], IN_CHAIN: []}
    for line in rules.splitlines():
        match = re.match(r"-A (\S+) .* -c (\d+) \d+", line)
        if match and match[1] in counts and " -j " not in line:
            counts[match[1]].append(int(match[2]))
    if len(counts[OUT_CHAIN]) != 2 or len(counts[IN_CHAIN]) != 1:
        raise TargetEnvironmentError(f"unexpected iptables counters: {rules!r}")
    return Traffic(contacts=sum(counts[OUT_CHAIN]), replies=counts[IN_CHAIN][0])


class FaultInjector:
    """Context manager owning the sidecar for one target -> dependency edge."""

    def __init__(
        self, stack: TargetStack, target: dict[str, Any], dependency: dict[str, Any], port: int
    ) -> None:
        self._sidecar = Sidecar(
            f"{stack.project}-injector", target["Id"], ("NET_ADMIN", "NET_RAW")
        )
        self._address = str(ipaddress.IPv4Address(shared_network_address(target, dependency)))
        self._port = str(port)
        self._delay_ms: int | None = None

    def __enter__(self) -> Self:
        self._sidecar.start()
        try:
            self._script(_MONITOR)
        except BaseException:
            self._sidecar.stop()
            raise
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._sidecar.stop()

    def _script(self, script: str, *settings: str) -> str:
        result = self._sidecar.call(
            "script", script=script, arguments=[self._address, self._port, *settings]
        )
        if result["exit_code"] != 0:
            raise TargetEnvironmentError(f"sidecar command failed: {result['stderr'].strip()}")
        return result["stdout"].strip()

    def inject(self, fault: Fault, trial_number: int = 1) -> None:
        """Apply one fault. The trial number varies the packet-loss pattern reproducibly."""
        if self.active_faults():
            raise TargetEnvironmentError("a fault is already active")
        time.sleep(ACK_SETTLE_SECONDS)
        match fault.type:
            case "reject" | "timeout":
                self._script(_BLOCK[fault.type])
            case "latency":
                self._shape("latency", str(fault.delay_ms))
                self._delay_ms = fault.delay_ms
            case "packet_loss":
                seed = fault.seed + trial_number - 1
                self._shape("packet_loss", str(fault.loss_percent), str(seed))
        logger.info("%s injected: %s:%s", fault.type, self._address, self._port)

    def _shape(self, kind: str, *settings: str) -> None:
        self._script(_SHAPE.replace("{netem}", _NETEM[kind]), *settings)

    def remove(self) -> None:
        """Remove whatever fault is active, and verify that nothing is left."""
        self._delay_ms = None
        self._script(_REMOVE)
        if leftover := self.active_faults():
            raise TargetEnvironmentError(f"the fault was not fully removed: {leftover!r}")
        logger.info("fault removed: %s:%s", self._address, self._port)

    def active_faults(self) -> str:
        return self._script(_ACTIVE_FAULTS)

    def discard_delayed_packets(self) -> None:
        """Empty the latency queue, so late packets are not attributed to the next request."""
        if self._delay_ms is None:
            return
        self._script(
            _DEVICE + 'tc qdisc del dev "$device" parent 1:4\n'
            'tc qdisc add dev "$device" parent 1:4 handle 40: netem ' + _NETEM["latency"],
            str(self._delay_ms),
        )

    def packets_lost(self) -> int:
        queues = json.loads(self._script(_DEVICE + 'tc -s -j qdisc show dev "$device"'))
        return sum(queue["drops"] for queue in queues if queue["kind"] == "netem")

    def probe(self) -> ConnectionProbe:
        """Attempt a TCP connection to the dependency from the target's namespace."""
        result = self._sidecar.call(
            "probe", address=self._address, port=int(self._port), timeout=PROBE_TIMEOUT_SECONDS
        )
        return ConnectionProbe.model_validate(result)

    def traffic(self) -> Traffic:
        return parse_traffic(self._script("iptables -v -S"))
