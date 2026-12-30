"""Records produced by an experiment."""

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel

from failfence.scenario import Scenario


class Phase(StrEnum):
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


class Classification(StrEnum):
    FAIL_OPEN = "confirmed_fail_open"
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


class ProbeOutcome(StrEnum):
    CONNECTED = "connected"
    REFUSED = "refused"
    TIMED_OUT = "timed_out"


class ConnectionProbe(BaseModel):
    """One TCP connection attempt from inside the target's network namespace."""

    outcome: ProbeOutcome
    elapsed_ms: float


class FaultEvidence(BaseModel):
    """Independent proof that the fault was active during the fault phase, and only then."""

    before: ConnectionProbe | None = None
    at_fault_start: ConnectionProbe | None = None
    at_fault_end: ConnectionProbe | None = None
    after: ConnectionProbe | None = None
    # Only measured for packet loss.
    packets_lost: int | None = None


class Verdict(BaseModel):
    spec_id: str
    classification: Classification
    reason: str


class Trial(BaseModel):
    trial_id: str
    canary: str
    target_image: str | None = None
    fault_evidence: FaultEvidence = FaultEvidence()
    observations: list[Observation] = []
    error: str | None = None
    duration_seconds: float = 0
    verdicts: list[Verdict] = []

    def observation(self, spec_id: str, phase: Phase) -> Observation | None:
        for item in self.observations:
            if item.spec_id == spec_id and item.phase == phase:
                return item
        return None


class ProbeResult(Verdict):
    """One probe's verdict across all trials."""

    trial_counts: dict[Classification, int]


class Finding(BaseModel):
    fingerprint: str
    title: str
    severity: str
    affected_service: str
    failed_dependency: str
    fault: str
    probe: str
    baseline_behaviour: str
    fault_behaviour: str
    recovery_behaviour: str
    policy_rationale: str
    reproduced: int
    trials: int
    evidence_trial: str
    remediation: str


class Experiment(BaseModel):
    experiment_id: str
    started_at: datetime
    scenario: Scenario
    trials: list[Trial]
    results: list[ProbeResult]
    findings: list[Finding]
