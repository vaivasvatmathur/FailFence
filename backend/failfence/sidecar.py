"""Connection to the agent container that shares the target's network namespace.

One long-lived `docker run -i` process carries all commands. Starting a separate
`docker exec` for each would dominate the run time. If FailFence dies, its end of
the pipe closes and the sidecar exits by itself.
"""

import json
import subprocess
import tempfile
import threading
from typing import Any

from failfence.environment import TargetEnvironmentError

INJECTOR_IMAGE = "failfence/injector:dev"
REPLY_TIMEOUT_SECONDS = 60


class Sidecar:
    def __init__(self, name: str, target_id: str, capabilities: tuple[str, ...]) -> None:
        self._name = name
        self._target_id = target_id
        self._capabilities = [f"--cap-add={capability}" for capability in capabilities]
        self._process: subprocess.Popen[str] | None = None
        self._stderr = tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace")

    def start(self) -> None:
        try:
            self._process = subprocess.Popen(
                [
                    "docker", "run", "--interactive", "--rm", "--name", self._name,
                    "--network", f"container:{self._target_id}",
                    "--cap-drop", "ALL", *self._capabilities,
                    "--security-opt", "no-new-privileges",
                    INJECTOR_IMAGE,
                ],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=self._stderr,
                text=True,
                encoding="utf-8",
            )
        except OSError as exc:
            raise TargetEnvironmentError(f"could not start the sidecar: {exc}") from exc

    def call(self, action: str, **arguments: object) -> dict[str, Any]:
        process = self._process
        if process is None or process.stdin is None or process.stdout is None:
            raise TargetEnvironmentError("the sidecar is not running")
        # Killing the client unblocks readline() if the agent never answers.
        watchdog = threading.Timer(REPLY_TIMEOUT_SECONDS, process.kill)
        watchdog.start()
        try:
            process.stdin.write(json.dumps({"action": action, "arguments": arguments}) + "\n")
            process.stdin.flush()
            line = process.stdout.readline()
        except OSError as exc:
            raise TargetEnvironmentError(f"lost the sidecar: {self._error_output()}") from exc
        finally:
            watchdog.cancel()
        if not line:
            raise TargetEnvironmentError(f"the sidecar stopped: {self._error_output()}")
        reply = json.loads(line)
        if "error" in reply:
            raise TargetEnvironmentError(f"sidecar {action} failed: {reply['error']}")
        return reply["result"]

    def _error_output(self) -> str:
        self._stderr.seek(0)
        return self._stderr.read().strip()

    def stop(self) -> None:
        process, self._process = self._process, None
        if process is None:
            return
        try:
            process.communicate(timeout=30)  # closes stdin, which ends the agent
        except (subprocess.TimeoutExpired, OSError) as exc:
            process.kill()
            raise TargetEnvironmentError(f"the sidecar did not stop: {exc!r}") from exc
        finally:
            self._stderr.close()
