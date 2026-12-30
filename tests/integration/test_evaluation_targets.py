"""The evaluation targets start, and the clearest result of each still holds."""

from pathlib import Path

import pytest

from failfence.environment import prepare_images, require_local_engine
from failfence.models import Classification
from failfence.orchestrator import run_experiments
from failfence.scenario import load_scenarios
from failfence.triage import TriageLog

pytestmark = pytest.mark.integration

EVALUATION = Path(__file__).parents[2] / "evaluation"


@pytest.mark.parametrize(
    ("app", "vulnerable", "safe"),
    [
        ("kong", "kong-rate-limit-default", "kong-rate-limit-strict"),
        ("apisix", "apisix-login-check-degraded", "apisix-login-check-default"),
        ("authorizer", "authorizer-login-lockout-default", "authorizer-login-lockout-strict"),
    ],
)
def test_refused_connections_are_classified(app: str, vulnerable: str, safe: str) -> None:
    require_local_engine()
    compose_file = EVALUATION / app / "compose.yml"
    prepare_images(compose_file)
    scenarios = [
        scenario
        for name in (vulnerable, safe)
        for scenario in load_scenarios(EVALUATION / app / "scenarios" / f"{name}.yaml", {"reject"})
    ]
    experiments = run_experiments(
        scenarios, compose_file, trials=1, parallel=4, triage=TriageLog({})
    )
    found = {e.scenario.source_id: e.results[0].classification for e in experiments}
    assert found == {
        vulnerable: Classification.FAIL_OPEN,
        safe: Classification.FAIL_CLOSED,
    }
