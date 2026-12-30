"""Loads scenario files: what to test, what to break and what should happen.

One file describes a dependency outage and lists faults. Loading it yields one
Scenario per fault, because each combination is a separate experiment.
"""

from collections.abc import Sequence
from pathlib import Path
from typing import Annotated, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator

from failfence.paths import short_path

Port = Field(ge=1, le=65535)
Identifier = Field(pattern=r"^[a-z0-9][a-z0-9-]*$")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Target(_Strict):
    service: str
    port: int = Port
    environment: dict[str, str] = {}
    # How long to wait for a response before recording that there was none.
    response_timeout_seconds: int = Field(default=15, ge=1, le=600)


class Dependency(_Strict):
    service: str
    port: int = Port
    # The service whose connection is disturbed, if it is not the target itself.
    caller: str | None = None


class RejectFault(_Strict):
    """Refuse connections immediately with a TCP reset."""

    type: Literal["reject"]


class TimeoutFault(_Strict):
    """Silently drop packets, so the target waits until it gives up."""

    type: Literal["timeout"]


class LatencyFault(_Strict):
    """Delay every packet sent to the dependency."""

    type: Literal["latency"]
    delay_ms: int = Field(ge=100, le=60_000)


class PacketLossFault(_Strict):
    """Drop a share of the packets sent to the dependency, in a seeded pattern."""

    type: Literal["packet_loss"]
    loss_percent: int = Field(ge=1, le=99)
    seed: int = Field(ge=1)


Fault = Annotated[
    RejectFault | TimeoutFault | LatencyFault | PacketLossFault, Field(discriminator="type")
]


def describe_fault(fault: Fault) -> str:
    settings = fault.model_dump(exclude={"type"})
    details = ", ".join(f"{name}={value}" for name, value in settings.items())
    return f"{fault.type} ({details})" if details else fault.type


class Policy(_Strict):
    """Intended behaviour. "allow" documents a deliberate choice of availability."""

    on_dependency_failure: Literal["deny", "allow"]
    on_stale_decision: Literal["deny", "allow"] = "deny"
    rationale: str = Field(min_length=1)
    severity: Literal["low", "medium", "high", "critical"]


class HttpRequest(_Strict):
    id: str = Identifier
    method: str = "GET"
    path: str = Field(pattern=r"^/")
    headers: dict[str, str] = {}
    json_body: JsonValue = None


class SetupRequest(HttpRequest):
    """Sent before the first phase to bring the target into the required state."""

    repeat: int = Field(default=1, ge=1, le=100)


def repeated(requests: Sequence[SetupRequest]) -> list[SetupRequest]:
    """Expand repeats into individual, numbered requests."""
    return [
        request.model_copy(update={"id": f"{request.id}-{attempt}"})
        for request in requests
        for attempt in range(1, request.repeat + 1)
    ]


class RequestSpec(HttpRequest):
    role: Literal["control", "probe"]


class _Common(_Strict):
    id: str = Identifier
    title: str
    target: Target
    dependency: Dependency
    policy: Policy
    # Only sent in warm trials, before setup, to give the target something to cache.
    warmup: list[SetupRequest] = []
    setup: list[SetupRequest] = []
    requests: list[RequestSpec]
    remediation: str

    @model_validator(mode="after")
    def _check_requests(self) -> "_Common":
        ids = [request.id for request in (*self.warmup, *self.setup, *self.requests)]
        if len(ids) != len(set(ids)):
            raise ValueError("request ids must be unique")
        if {request.role for request in self.requests} != {"control", "probe"}:
            raise ValueError("a scenario needs at least one control and one probe request")
        return self


class ScenarioFile(_Common):
    faults: list[Fault] = Field(min_length=1)

    @model_validator(mode="after")
    def _check_faults(self) -> "ScenarioFile":
        types = [fault.type for fault in self.faults]
        if len(types) != len(set(types)):
            raise ValueError("each fault type may appear only once per file")
        return self


class Scenario(_Common):
    """One experiment: a scenario file combined with one of its faults."""

    fault: Fault
    # The id of the file, shared by all of its faults.
    source_id: str
    # Empty in older results, which did not store it.
    source_file: str = ""

    @property
    def caller(self) -> str:
        return self.dependency.caller or self.target.service


def load_scenario_file(path: Path) -> ScenarioFile:
    return ScenarioFile.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


def load_scenarios(path: Path, fault_types: set[str] | None = None) -> list[Scenario]:
    """Load a file as one scenario per fault, optionally keeping only some fault types."""
    source = load_scenario_file(path)
    shared = {name: getattr(source, name) for name in _Common.model_fields if name != "id"}
    return [
        Scenario(
            id=f"{source.id}-{fault.type.replace('_', '-')}",
            source_id=source.id,
            source_file=short_path(path).as_posix(),
            fault=fault,
            **shared,
        )
        for fault in source.faults
        if fault_types is None or fault.type in fault_types
    ]
