"""Scenario files: what to test, what to break, and what behaviour is intended."""

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

Port = Field(ge=1, le=65535)
Identifier = Field(pattern=r"^[a-z0-9][a-z0-9-]*$")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Target(_Strict):
    service: str
    port: int = Port
    environment: dict[str, str] = {}


class Fault(_Strict):
    type: Literal["reject"]
    dependency: str
    port: int = Port


class Policy(_Strict):
    on_dependency_failure: Literal["deny"]
    rationale: str
    severity: Literal["low", "medium", "high", "critical"]


class RequestSpec(_Strict):
    id: str = Identifier
    role: Literal["control", "probe"]
    method: str = "GET"
    path: str = Field(pattern=r"^/")
    headers: dict[str, str] = {}


class Scenario(_Strict):
    id: str = Identifier
    title: str
    target: Target
    fault: Fault
    policy: Policy
    requests: list[RequestSpec]
    remediation: str

    @model_validator(mode="after")
    def _check_requests(self) -> "Scenario":
        ids = [request.id for request in self.requests]
        if len(ids) != len(set(ids)):
            raise ValueError("request ids must be unique")
        if {request.role for request in self.requests} != {"control", "probe"}:
            raise ValueError("a scenario needs at least one control and one probe request")
        return self


def load_scenario(path: Path) -> Scenario:
    return Scenario.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
