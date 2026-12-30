"""The main dashboard pages, used the way a person would."""

import re

import pytest
from playwright.sync_api import expect

from failfence.triage import load_triage

FAIL_OPEN = "auth-outage-fail-open"


def board_row(page, scenario):
    return page.get_by_role("row").filter(has=page.get_by_text(scenario, exact=True))


def open_finding(page, dashboard):
    dashboard.open(page, "findings")
    page.get_by_role("link", name="documents-api grants access when auth-service fails").click()


def test_board_shows_the_latest_verdicts(page, dashboard):
    dashboard.open(page, "board")
    expect(page.get_by_text("Latest results: 1 show a weakness, 1 stayed closed")).to_be_visible()
    expect(board_row(page, FAIL_OPEN)).to_contain_text("Fail-open")
    expect(board_row(page, "auth-outage-fail-closed")).to_contain_text("Fail-closed")
    expect(board_row(page, "auth-cache-evicted")).to_contain_text("Not run")
    expect(board_row(page, "auth-cache-evicted")).to_contain_text("Not in scenario")


def test_each_target_has_its_own_board(page, dashboard):
    dashboard.open(page, "board")
    targets = page.get_by_role("navigation", name="Target environment")
    targets.get_by_role("link", name="kong").click()
    expect(page.get_by_text("No results yet")).to_be_visible()
    expect(page.get_by_text("kong-rate-limit-default", exact=True)).to_be_visible()
    expect(page.get_by_text(FAIL_OPEN, exact=True)).to_have_count(0)


def test_run_shows_progress_and_then_the_result(page, dashboard):
    dashboard.open(page, "board")
    run = page.get_by_role("button", name="Run experiments")
    expect(run).to_be_disabled()
    # The fake trials always grant access, so this scenario's verdict must change.
    row = board_row(page, "auth-outage-fail-closed")
    expect(row.get_by_role("link", name="Fail-closed")).to_have_count(1)
    row.get_by_role("checkbox").check()
    page.get_by_role("checkbox", name="Timeout").uncheck()
    expect(page.get_by_text("1 experiment, 4 trials in new containers")).to_be_visible()
    run.click()

    expect(page.get_by_role("progressbar")).to_be_visible()
    expect(page.get_by_text("0 of 4 steps")).to_be_visible()
    dashboard.finish_trials.set()
    expect(page.get_by_role("progressbar")).to_have_count(0)
    expect(row.get_by_role("link", name="Fail-open")).to_have_count(1)
    expect(row.get_by_role("link", name="Fail-closed")).to_have_count(0)


def test_run_can_be_stopped(page, dashboard):
    dashboard.open(page, "board")
    board_row(page, "policy-outage-fail-open").get_by_role("checkbox").check()
    page.get_by_label("Trials per cache state").fill("10")
    page.get_by_role("button", name="Run experiments").click()
    page.get_by_role("button", name="Stop").click()
    expect(page.get_by_role("button", name="Stopping after current trials")).to_be_disabled()
    dashboard.finish_trials.set()
    expect(page.get_by_role("progressbar")).to_have_count(0)
    [job] = page.request.get(f"{dashboard.url}/api/jobs").json()
    assert job["status"] == "cancelled"
    expect(board_row(page, "policy-outage-fail-open").get_by_role("link")).to_have_count(0)


def test_finding_shows_evidence_and_how_to_reproduce_it(page, dashboard):
    open_finding(page, dashboard)
    expect(page.get_by_text(re.compile("HTTP 200, access granted, canary present"))).to_be_visible()
    command = f'python -m failfence run "scenarios/{FAIL_OPEN}.yaml" --fault reject --trials 2'
    expect(page.get_by_text(command)).to_be_visible()
    expect(page.get_by_role("heading", name="Remediation")).to_be_visible()


def test_finding_can_be_reviewed(page, dashboard):
    open_finding(page, dashboard)
    page.get_by_label("Decision").select_option("accepted_risk")
    page.get_by_label("Accepted until").fill("2999-01-01")
    page.get_by_label("Reason").fill("short outage")
    page.get_by_label("Reviewer").fill("sec")
    page.get_by_role("button", name="Save decision").click()
    expect(page.get_by_role("heading", name="Risk accepted")).to_be_visible()
    [decision] = load_triage(dashboard.settings.triage_file).root.values()
    assert (decision.decision, decision.reason) == ("accepted_risk", "short outage")
    page.get_by_role("link", name="All findings").click()
    expect(page.get_by_role("heading", name="Reviewed (1)")).to_be_visible()


def test_history_can_be_filtered_and_opens_the_evidence(page, dashboard):
    dashboard.open(page, "history")
    rows = page.locator("tbody tr")
    expect(rows).to_have_count(2)
    page.get_by_label("Verdict").select_option("Fail-open")
    expect(rows).to_have_count(1)
    page.get_by_role("link", name=FAIL_OPEN).click()

    probe = page.get_by_role("row").filter(has_text="Probe: must stay denied")
    expect(probe).to_contain_text("Access granted")
    # A cold trial has no baseline, a warm one does.
    expect(probe).to_contain_text("Not sent, so that nothing could be cached")
    page.get_by_role("group", name="warm trials").get_by_role("button").first.click()
    expect(probe).not_to_contain_text("Not sent")


def test_map_draws_the_graph_and_follows_a_request(page, dashboard):
    dashboard.open(page, "map")
    graph = page.get_by_role("img", name="Service graph")
    for service in ("client", "documents-api", "auth-service", "redis"):
        expect(graph.get_by_text(service, exact=True)).to_be_visible()
    page.get_by_label("Follow a request").select_option(f"{FAIL_OPEN}/valid-token")
    expect(page.get_by_role("img", name="Path of valid-token")).to_be_visible()


@pytest.mark.parametrize("path", ["board", "findings", "finding", "history", "experiment", "map"])
def test_pages_fit_on_a_phone(page, dashboard, path):
    page.set_viewport_size({"width": 390, "height": 844})
    if path == "finding":
        open_finding(page, dashboard)
    else:
        dashboard.open(page, f"experiments/{FAIL_OPEN}-0" if path == "experiment" else path)
    expect(page.locator("main h1")).to_be_visible()
    page.wait_for_load_state("networkidle")
    assert page.evaluate("document.documentElement.scrollWidth") <= 390


def test_unknown_addresses_are_explained(page, dashboard):
    dashboard.open(page, "findings/nope")
    expect(page.get_by_role("alert")).to_have_text("There is no finding nope.")
    dashboard.open(page, "board/nope")
    expect(page.get_by_role("alert")).to_have_text("There is no target nope.")
