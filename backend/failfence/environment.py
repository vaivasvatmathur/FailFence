"""Hermetic target stacks: one throwaway Compose project per trial."""

import json
import logging
import os
import subprocess
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

PROJECT_PREFIX = "failfence-"
TARGET_LABEL = "com.failfence.target"
LOCAL_ENDPOINTS = ("unix://", "npipe://")


class TargetEnvironmentError(RuntimeError):
    """The local test environment could not be prepared, inspected or removed."""


def docker(*args: str, env: dict[str, str] | None = None, timeout: float = 120) -> str:
    """Run a Docker CLI command without a shell and return its stdout."""
    try:
        result = subprocess.run(
            ["docker", *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env={**os.environ, **(env or {})},
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise TargetEnvironmentError(f"docker {args[0]} could not complete: {exc}") from exc
    if result.returncode != 0:
        raise TargetEnvironmentError(f"docker {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout.strip()


def require_local_engine() -> None:
    """Refuse to inject faults through a remote Docker engine."""
    endpoint = os.environ.get("DOCKER_HOST") or docker(
        "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"
    )
    if not endpoint.startswith(LOCAL_ENDPOINTS):
        raise TargetEnvironmentError(f"refusing to use non-local Docker endpoint {endpoint!r}")
    docker("version", "--format", "{{.Server.Version}}")


def build_images(compose_file: Path) -> None:
    docker("compose", "-f", str(compose_file), "--profile", "tools", "build", timeout=600)


class TargetStack:
    """A Compose project that exists for a single trial."""

    def __init__(self, compose_file: Path, project: str, environment: dict[str, str]) -> None:
        if not project.startswith(PROJECT_PREFIX):
            raise ValueError(f"project name must start with {PROJECT_PREFIX!r}")
        self.project = project
        self._compose_file = compose_file
        self._environment = environment

    def _compose(self, *args: str) -> str:
        return docker(
            "compose", "-f", str(self._compose_file), "-p", self.project, *args,
            env=self._environment,
        )

    def up(self) -> None:
        self._compose("up", "--detach", "--no-build", "--wait", "--wait-timeout", "60")

    def down(self) -> None:
        self._compose("down", "--volumes", "--remove-orphans", "--timeout", "2")

    def base_url(self, service: str, port: int) -> str:
        address = self._compose("port", service, str(port))
        if not address.startswith("127.0.0.1:"):
            raise TargetEnvironmentError(f"{service} is not published on loopback only: {address!r}")
        return f"http://{address}"

    def container(self, service: str) -> dict[str, Any]:
        """Inspect a service's container after checking that it belongs to this stack."""
        container_id = self._compose("ps", "--quiet", service)
        if not container_id or "\n" in container_id:
            raise TargetEnvironmentError(f"expected exactly one running container for {service!r}")
        details = json.loads(docker("inspect", container_id))[0]
        assert_in_scope(details, self.project)
        return details


def assert_in_scope(container: dict[str, Any], project: str) -> None:
    labels = container["Config"].get("Labels") or {}
    if (
        labels.get(TARGET_LABEL) != "true"
        or labels.get("com.docker.compose.project") != project
    ):
        raise TargetEnvironmentError(f"container {container['Id'][:12]} is not a FailFence target")


def shared_network_address(target: dict[str, Any], dependency: dict[str, Any]) -> str:
    """Return the dependency's IPv4 address on the one network it shares with the target."""
    target_networks = target["NetworkSettings"]["Networks"]
    dependency_networks = dependency["NetworkSettings"]["Networks"]
    shared = target_networks.keys() & dependency_networks.keys()
    if len(shared) != 1:
        raise TargetEnvironmentError(f"expected one shared network, found {sorted(shared)}")
    return dependency_networks[shared.pop()]["IPAddress"]


def cleanup_leftovers(compose_file: Path) -> list[str]:
    """Remove trial stacks left behind by an interrupted run."""
    listing = docker(
        "ps", "--all", "--filter", f"label={TARGET_LABEL}=true",
        "--format", '{{.Label "com.docker.compose.project"}}',
    )
    projects = sorted({p for p in listing.splitlines() if p.startswith(PROJECT_PREFIX)})
    for project in projects:
        sidecar = docker("ps", "--all", "--quiet", "--filter", f"name=^{project}-injector$")
        if sidecar:
            docker("rm", "--force", sidecar)
        TargetStack(compose_file, project, {}).down()
        logger.info("removed %s", project)
    return projects
