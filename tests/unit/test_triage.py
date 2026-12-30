"""Review decisions change a finding's status, but only within their limits."""

from datetime import date
from pathlib import Path

import pytest
from pydantic import ValidationError

from failfence.models import Classification, TriageStatus
from failfence.scenario import Policy
from failfence.triage import (
    TriageDecision,
    TriageLog,
    load_triage,
    record_decision,
    triage_status,
)

TODAY = date(2026, 6, 15)
OPEN = Classification.FAIL_OPEN
STALE = Classification.STALE_GRANT


def policy(outage: str = "deny", stale: str = "deny") -> Policy:
    return Policy.model_validate(
        {
            "on_dependency_failure": outage,
            "on_stale_decision": stale,
            "rationale": "because",
            "severity": "high",
        }
    )


def decide(decision: str, expires: date | None = None) -> TriageDecision:
    return TriageDecision.model_validate(
        {
            "decision": decision,
            "reason": "reviewed",
            "reviewer": "sec-team",
            "decided_on": date(2026, 6, 1),
            "expires_on": expires,
        }
    )


@pytest.mark.parametrize(
    ("kind", "intended", "decision", "expected"),
    [
        (OPEN, policy(), None, TriageStatus.NEEDS_TRIAGE),
        (OPEN, policy(outage="allow"), None, TriageStatus.ALLOWED_BY_POLICY),
        (OPEN, policy(stale="allow"), None, TriageStatus.NEEDS_TRIAGE),
        (STALE, policy(stale="allow"), None, TriageStatus.ALLOWED_BY_POLICY),
        (STALE, policy(outage="allow"), None, TriageStatus.NEEDS_TRIAGE),
        (OPEN, policy(), decide("confirmed"), TriageStatus.CONFIRMED),
        (OPEN, policy(), decide("false_positive"), TriageStatus.FALSE_POSITIVE),
        (OPEN, policy(), decide("accepted_risk", TODAY), TriageStatus.ACCEPTED_RISK),
        (OPEN, policy(), decide("accepted_risk", date(2026, 6, 14)), TriageStatus.NEEDS_TRIAGE),
    ],
)
def test_status(kind, intended, decision, expected):
    status, note = triage_status(kind, intended, decision, TODAY)
    assert status is expected
    assert note


def test_accepted_risk_needs_an_expiry_date():
    with pytest.raises(ValidationError, match="expiry"):
        decide("accepted_risk")


def test_decisions_survive_a_round_trip(tmp_path: Path):
    path = tmp_path / "triage.yaml"
    assert load_triage(path) == TriageLog({})
    accepted = decide("accepted_risk", date(2026, 12, 31))
    record_decision(path, "0123456789ab", decide("confirmed"))
    record_decision(path, "111111111111", decide("false_positive"))  # all digits: must stay text
    record_decision(path, "0123456789ab", accepted)
    assert load_triage(path).root == {
        "0123456789ab": accepted,
        "111111111111": decide("false_positive"),
    }
