"""Starts and removes the target stacks. Every trial gets its own Compose project."""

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


def require_local_engine() -> str:
    """Return the engine version. Raises an error if the engine is not local."""
    endpoint = os.environ.get("DOCKER_HOST") or docker(
        "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"
    )
    if not endpoint.startswith(LOCAL_ENDPOINTS):
        raise TargetEnvironmentError(f"refusing to use non-local Docker endpoint {endpoint!r}")
    return docker("version", "--format", "{{.Server.Version}}")


def prepare_images(compose_file: Path) -> None:
    """Build local images and pull missing ones, so that trials never wait for either."""
    compose = ("compose", "-f", str(compose_file), "--profile", "tools")
    docker(*compose, "build", timeout=600)
    docker(*compose, "pull", "--ignore-buildable", "--policy", "missing", "--quiet", timeout=600)


def compose_model(compose_file: Path) -> dict[str, Any]:
    """Return the Compose file with defaults applied, as Docker Compose understands it."""
    return json.loads(docker("compose", "-f", str(compose_file), "config", "--format", "json"))


class TargetStack:
    """A Compose project that exists for a single trial."""

    def __init__(self, compose_file: Path, project: str, environment: dict[str, str]) -> None:
        if not project.startswith(PROJECT_PREFIX):
            raise ValueError(f"project name must start with {PROJECT_PREFIX!r}")
        self.project = project
        self._compose_file = compose_file
        self._environment = environment
        self._containers: list[dict[str, Any]] | None = None

    def _compose(self, *args: str) -> str:
        return docker(
            "compose", "-f", str(self._compose_file), "-p", self.project, *args,
            env=self._environment,
        )

    def up(self) -> None:
        self._compose("up", "--detach", "--no-build", "--wait", "--wait-timeout", "60")

    def down(self) -> None:
        # The stack is disposable, so there is no reason to wait for a graceful stop.
        self._compose("down", "--volumes", "--remove-orphans", "--timeout", "0")

    def base_url(self, service: str, port: int) -> str:
        bindings = self.container(service)["NetworkSettings"]["Ports"].get(f"{port}/tcp") or []
        if [binding["HostIp"] for binding in bindings] != ["127.0.0.1"]:
            raise TargetEnvironmentError(f"{service} is not published on loopback only: {bindings}")
        return f"http://127.0.0.1:{bindings[0]['HostPort']}"

    def container(self, service: str) -> dict[str, Any]:
        """Return a service's container details after checking that it is in scope."""
        matches = [
            details
            for details in self._inspect_all()
            if details["Config"]["Labels"].get("com.docker.compose.service") == service
        ]
        if len(matches) != 1:
            raise TargetEnvironmentError(f"expected exactly one running container for {service!r}")
        assert_in_scope(matches[0], self.project)
        return matches[0]

    def images(self) -> dict[str, str]:
        return {
            details["Config"]["Labels"]["com.docker.compose.service"]: details["Image"]
            for details in self._inspect_all()
        }

    def containers(self) -> dict[str, dict[str, Any]]:
        """Return every container of the stack by service name."""
        services = [c["Config"]["Labels"]["com.docker.compose.service"] for c in self._inspect_all()]
        return {service: self.container(service) for service in services}

    def _inspect_all(self) -> list[dict[str, Any]]:
        # Containers do not change during a trial, so one inspection is enough.
        if self._containers is not None:
            return self._containers
        label = f"label=com.docker.compose.project={self.project}"
        ids = docker("ps", "--quiet", "--filter", label).split()
        containers: list[dict[str, Any]] = json.loads(docker("inspect", *ids)) if ids else []
        self._containers = containers
        return containers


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
        TargetStack(compose_file, project, {}).down()
        logger.info("removed %s", project)
    return projects
