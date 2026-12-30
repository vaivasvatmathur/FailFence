"""Runs inside the target's network namespace and executes commands sent by FailFence.

Protocol: one JSON object per line on stdin, one JSON object per line on stdout.
The agent, and with it the sidecar, exits when stdin closes.
"""

import json
import socket
import struct
import subprocess
import sys
import threading
import time


def run_script(script: str, arguments: list[str]) -> dict[str, object]:
    result = subprocess.run(
        ["sh", "-ec", script, "sh", *arguments], capture_output=True, text=True, timeout=30
    )
    return {"exit_code": result.returncode, "stdout": result.stdout, "stderr": result.stderr}


def probe(address: str, port: int, timeout: float) -> dict[str, object]:
    """Time one TCP connection attempt."""
    started = time.monotonic()
    try:
        socket.create_connection((address, port), timeout=timeout).close()
        outcome = "connected"
    except ConnectionRefusedError:
        outcome = "refused"
    except TimeoutError:
        outcome = "timed_out"
    return {"outcome": outcome, "elapsed_ms": round((time.monotonic() - started) * 1000, 1)}


def listening_ports() -> set[int]:
    ports = set()
    for path in ("/proc/net/tcp", "/proc/net/tcp6"):
        with open(path, encoding="ascii") as table:
            for entry in table.readlines()[1:]:
                fields = entry.split()
                if fields[3] == "0A":  # LISTEN
                    ports.add(int(fields[1].rsplit(":", 1)[1], 16))
    return ports


class Capture:
    """Records which remote TCP services this network namespace sends requests to."""

    ALL_PROTOCOLS, IPV4, TCP, OUTGOING = 0x0003, 0x0800, 6, 4
    QUIET_SECONDS = 0.05
    # Missing from Python's socket module; value from Linux's asm-generic/socket.h.
    SO_TIMESTAMPNS = 35

    def __init__(self) -> None:
        self._stopping = threading.Event()
        self._thread: threading.Thread | None = None
        # (remote address, remote port, local port) -> time of the first outgoing packet
        self._sent: dict[tuple[str, int, int], float] = {}

    def start(self) -> dict[str, object]:
        if self._thread is not None:
            raise OSError("a capture is already running")
        # Cooked packet sockets start at the IP header and also see outgoing packets.
        packets = socket.socket(
            socket.AF_PACKET, socket.SOCK_DGRAM, socket.htons(self.ALL_PROTOCOLS)
        )
        # The kernel's own times. Reading the clock here instead would measure when this thread
        # was scheduled, which can reverse the order of packets seen by different sidecars.
        packets.setsockopt(socket.SOL_SOCKET, self.SO_TIMESTAMPNS, 1)
        packets.settimeout(self.QUIET_SECONDS)
        self._sent = {}
        self._stopping.clear()
        self._thread = threading.Thread(target=self._run, args=(packets,), daemon=True)
        self._thread.start()
        return {}

    def _run(self, packets: socket.socket) -> None:
        with packets:
            while True:
                try:
                    data, ancillary, _, source = packets.recvmsg(128, 64)
                except TimeoutError:
                    if self._stopping.is_set():
                        return
                    continue
                interface, protocol, direction, *_ = source
                if interface != "lo" and protocol == self.IPV4 and direction == self.OUTGOING:
                    self._record(data, self._sent_at(ancillary))

    def _sent_at(self, ancillary: list[tuple[int, int, bytes]]) -> float:
        for level, kind, value in ancillary:
            if level == socket.SOL_SOCKET and kind == self.SO_TIMESTAMPNS:
                seconds, nanoseconds = struct.unpack_from("@ll", value)
                return seconds + nanoseconds / 1e9
        raise OSError("the kernel did not timestamp a packet")

    def _record(self, data: bytes, sent_at: float) -> None:
        header = (data[0] & 0x0F) * 4
        if data[9] != self.TCP or len(data) < header + 14:
            return
        local_port, remote_port = struct.unpack_from("!HH", data, header)
        flags = data[header + 13]
        # A new connection (SYN) or data (PSH); teardown and bare acknowledgements are not use.
        if flags & 0x0A:
            key = (socket.inet_ntoa(data[16:20]), remote_port, local_port)
            self._sent.setdefault(key, sent_at)

    def stop(self) -> dict[str, object]:
        """Wait for the network to be briefly quiet, then return outbound contacts."""
        if self._thread is None:
            raise OSError("no capture is running")
        self._stopping.set()
        self._thread.join(timeout=10)
        self._thread = None
        served = listening_ports()
        contacts: dict[tuple[str, int], float] = {}
        for (address, port, local_port), seen_at in list(self._sent.items()):
            # Packets from a listening port are answers to this service's own clients.
            if local_port not in served:
                known = contacts.get((address, port), seen_at)
                contacts[address, port] = min(known, seen_at)
        return {
            "contacts": [
                {"address": address, "port": port, "first_seen": seen_at}
                for (address, port), seen_at in contacts.items()
            ]
        }


capture = Capture()
ACTIONS = {
    "script": run_script,
    "probe": probe,
    "capture_start": capture.start,
    "capture_stop": capture.stop,
}

for line in sys.stdin:
    command = json.loads(line)
    try:
        reply = {"result": ACTIONS[command["action"]](**command["arguments"])}
    except (OSError, subprocess.SubprocessError) as exc:
        reply = {"error": repr(exc)}
    print(json.dumps(reply), flush=True)
