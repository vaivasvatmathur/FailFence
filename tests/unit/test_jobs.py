"""Jobs run one at a time, report failures and can be cancelled."""

import threading
import time

import pytest

from failfence.jobs import JobControl, JobRunner, JobStatus
from failfence.orchestrator import RunCancelled


@pytest.fixture
def runner():
    runner = JobRunner()
    yield runner
    runner.shutdown()


def wait_for(runner: JobRunner, job_id: str, status: JobStatus):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        [job] = [job for job in runner.jobs() if job.job_id == job_id]
        if job.status is status:
            return job
        time.sleep(0.01)
    raise AssertionError(f"job is {job.status}, expected {status}")


def test_success_with_progress(runner):
    def work(control: JobControl) -> None:
        control.step()
        control.step()

    job = runner.submit("t", 2, work, cancellable=True)
    done = wait_for(runner, job.job_id, JobStatus.SUCCEEDED)
    assert (done.steps_done, done.error) == (2, None)
    assert done.finished_at is not None


def test_failure_keeps_the_message(runner):
    def work(control: JobControl) -> None:
        raise RuntimeError("docker went away")

    job = runner.submit("t", 1, work, cancellable=True)
    assert wait_for(runner, job.job_id, JobStatus.FAILED).error == "docker went away"


def test_jobs_do_not_overlap_and_queued_jobs_can_be_cancelled(runner):
    release, ran = threading.Event(), []
    first = runner.submit("a", 1, lambda control: release.wait(5) and None, cancellable=True)
    second = runner.submit("b", 1, lambda control: ran.append(1), cancellable=True)
    wait_for(runner, first.job_id, JobStatus.RUNNING)
    assert runner.jobs()[0].status is JobStatus.QUEUED
    runner.cancel(second.job_id)
    release.set()
    wait_for(runner, first.job_id, JobStatus.SUCCEEDED)
    wait_for(runner, second.job_id, JobStatus.CANCELLED)
    assert ran == []


def test_running_job_notices_cancellation(runner):
    def work(control: JobControl) -> None:
        assert control.cancelled.wait(5)
        raise RunCancelled

    job = runner.submit("t", 1, work, cancellable=True)
    wait_for(runner, job.job_id, JobStatus.RUNNING)
    runner.cancel(job.job_id)
    wait_for(runner, job.job_id, JobStatus.CANCELLED)
    assert runner.cancel("missing") is None
