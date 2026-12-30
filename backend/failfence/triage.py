"""Review decisions about findings, kept in a file that belongs in version control.

A decision applies to a fingerprint: one weakness, whichever fault revealed it. It
never hides a finding; it only determines whether the finding still counts as open.
"""

from datetime import date
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, RootModel, model_validator

from failfence.models import Classification, TriageStatus
from failfence.scenario import Policy


class TriageDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    decision: Literal["confirmed", "accepted_risk", "false_positive"]
    reason: str = Field(min_length=1)
    reviewer: str = Field(min_length=1)
    decided_on: date
    expires_on: date | None = None

    @model_validator(mode="after")
    def _require_expiry(self) -> "TriageDecision":
        if self.decision == "accepted_risk" and self.expires_on is None:
            raise ValueError("an accepted risk needs an expiry date")
        return self


class TriageLog(RootModel[dict[str, TriageDecision]]):
    """Fingerprint -> latest decision."""


def load_triage(path: Path) -> TriageLog:
    if not path.exists():
        return TriageLog({})
    return TriageLog.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")) or {})


def record_decision(path: Path, fingerprint: str, decision: TriageDecision) -> None:
    log = load_triage(path)
    log.root[fingerprint] = decision
    data = log.model_dump(exclude_none=True)
    path.write_text(yaml.safe_dump(data, sort_keys=True, allow_unicode=True), encoding="utf-8")


def triage_status(
    kind: Classification, policy: Policy, decision: TriageDecision | None, today: date
) -> tuple[TriageStatus, str]:
    """Combine the documented policy with a reviewer's decision, if there is one."""
    intended = (
        policy.on_dependency_failure
        if kind is Classification.FAIL_OPEN
        else policy.on_stale_decision
    )
    if intended == "allow":
        return TriageStatus.ALLOWED_BY_POLICY, "The scenario documents this as intended behaviour."
    if decision is None:
        return TriageStatus.NEEDS_TRIAGE, "This violates the documented policy; not reviewed yet."
    if decision.expires_on is not None and decision.expires_on < today:
        return TriageStatus.NEEDS_TRIAGE, (
            f"The decision {decision.decision!r} by {decision.reviewer} expired on "
            f"{decision.expires_on}."
        )
    until = f", valid until {decision.expires_on}" if decision.expires_on else ""
    return TriageStatus(decision.decision), (
        f"{decision.reason} ({decision.reviewer}, {decision.decided_on}{until})"
    )
