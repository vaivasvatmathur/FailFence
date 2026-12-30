"""Runs inside the target's network namespace and executes commands sent by FailFence.

Protocol: one JSON object per line on stdin, one JSON object per line on stdout.
The agent, and with it the sidecar, exits when stdin closes.
"""

import json
import socket
import subprocess
import sys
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


ACTIONS = {"script": run_script, "probe": probe}

for line in sys.stdin:
    command = json.loads(line)
    try:
        reply = {"result": ACTIONS[command["action"]](**command["arguments"])}
    except (OSError, subprocess.SubprocessError) as exc:
        reply = {"error": repr(exc)}
    print(json.dumps(reply), flush=True)
