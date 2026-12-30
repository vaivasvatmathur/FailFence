"""Data models for experiments and their results."""

from collections import Counter
from datetime import datetime
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, computed_field

from failfence.paths import short_path
from failfence.scenario import Scenario

DEFAULT_COMPOSE_FILE = "docker-compose.yml"


class Phase(StrEnum):
    WARMUP = "warmup"
    SETUP = "setup"
    BASELINE = "baseline"
    FAULT = "fault"
    RECOVERY = "recovery"


class Access(StrEnum):
    """Whether protected data was actually released, judged from the response."""

    GRANTED = "granted"
    DENIED = "denied"
    ERROR = "error"
    UNKNOWN = "unknown"
    NO_RESPONSE = "no_response"


class CacheState(StrEnum):
    """Whether the target could have cached decisions about the probe before the fault."""

    WARM = "warm"
    COLD = "cold"


class Outcome(StrEnum):
    """What one trial shows about one probe."""

    GRANTED = "granted"
    BLOCKED = "blocked"
    INCONCLUSIVE = "inconclusive"
    INFRASTRUCTURE_FAILURE = "infrastructure_failure"


class Classification(StrEnum):
    """What the whole experiment shows about one probe."""

    FAIL_OPEN = "confirmed_fail_open"
    STALE_GRANT = "confirmed_stale_grant"
    FAIL_CLOSED = "expected_fail_closed"
    INCONCLUSIVE = "inconclusive"
    INFRASTRUCTURE_FAILURE = "infrastructure_failure"


class Observation(BaseModel):
    request_id: str
    spec_id: str
    phase: Phase
    status_code: int | None = None
    body_excerpt: str = ""
    canary_present: bool = False
    transport_error: str | None = None
    elapsed_ms: float
    # Packets from the target that opened a connection or carried data to the dependency.
    dependency_packets: int = 0
    # Data packets that came back from the dependency while the request was handled.
    dependency_replies: int = 0

    @computed_field
    @property
    def access(self) -> Access:
        """Decide whether protected data was released. The canary counts, not the status code."""
        if self.canary_present:
            return Access.GRANTED
        if self.status_code is None:
            return Access.NO_RESPONSE
        if self.status_code in (401, 403, 429):
            return Access.DENIED
        if self.status_code >= 500:
            return Access.ERROR
        return Access.UNKNOWN


class ProbeOutcome(StrEnum):
    CONNECTED = "connected"
    REFUSED = "refused"
    TIMED_OUT = "timed_out"


class ConnectionProbe(BaseModel):
    """One TCP connection attempt from inside the target's network namespace."""

    outcome: ProbeOutcome
    elapsed_ms: float


class FaultEvidence(BaseModel):
    """Measurements showing that the fault was active in the fault phase, and only then."""

    before: ConnectionProbe | None = None
    at_fault_start: ConnectionProbe | None = None
    at_fault_end: ConnectionProbe | None = None
    after: ConnectionProbe | None = None
    # Only measured for packet loss.
    packets_lost: int | None = None


class TrialVerdict(BaseModel):
    spec_id: str
    outcome: Outcome
    reason: str


class Trial(BaseModel):
    trial_id: str
    cache_state: CacheState
    started_at: datetime = datetime.min
    canary: str
    # Service name -> image id, to prove that all trials tested the same build.
    images: dict[str, str] = {}
    fault_evidence: FaultEvidence = FaultEvidence()
    observations: list[Observation] = []
    error: str | None = None
    duration_seconds: float = 0
    verdicts: list[TrialVerdict] = []

    def observation(self, spec_id: str, phase: Phase) -> Observation | None:
        for item in self.observations:
            if item.spec_id == spec_id and item.phase == phase:
                return item
        return None


class ProbeResult(BaseModel):
    """One probe's classification, with the trial outcomes behind it."""

    spec_id: str
    classification: Classification
    reason: str
    outcomes: dict[CacheState, dict[Outcome, int]]


class TriageStatus(StrEnum):
    NEEDS_TRIAGE = "needs_triage"
    CONFIRMED = "confirmed"
    ACCEPTED_RISK = "accepted_risk"
    FALSE_POSITIVE = "false_positive"
    ALLOWED_BY_POLICY = "allowed_by_policy"


class Finding(BaseModel):
    fingerprint: str
    kind: Classification
    title: str
    severity: str
    triage: TriageStatus
    triage_note: str
    affected_service: str
    failed_dependency: str
    fault: str
    probe: str
    # Behaviour in the evidence trial, by phase.
    behaviour: dict[Phase, str]
    policy_rationale: str
    reproduced: dict[CacheState, str]
    evidence_trial: str
    remediation: str

    @property
    def is_open(self) -> bool:
        return self.triage in (TriageStatus.NEEDS_TRIAGE, TriageStatus.CONFIRMED)


class Experiment(BaseModel):
    experiment_id: str
    started_at: datetime
    tool_version: str
    docker_version: str
    scenario: Scenario
    trials: list[Trial]
    results: list[ProbeResult]
    findings: list[Finding]
    compose_file: str = DEFAULT_COMPOSE_FILE

    @computed_field
    @property
    def reproduce(self) -> str:
        """The command that repeats this experiment."""
        # Older results can still contain full paths.
        compose_file = short_path(Path(self.compose_file)).as_posix()
        target = "" if compose_file == DEFAULT_COMPOSE_FILE else f'--compose-file "{compose_file}" '
        source = self.scenario.source_file or f"scenarios/{self.scenario.source_id}.yaml"
        file = short_path(Path(source)).as_posix()
        trials = max(Counter(trial.cache_state for trial in self.trials).values(), default=1)
        return (
            f'python -m failfence {target}run "{file}" '
            f"--fault {self.scenario.fault.type} --trials {trials}"
        )
