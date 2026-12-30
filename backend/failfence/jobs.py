"""Background work started from the dashboard, one job at a time.

Jobs do not overlap because every stack needs Docker networks, which are limited.
Only their status lives here, in memory; results go to the store.
"""

import logging
import secrets
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel

from failfence.orchestrator import RunCancelled

logger = logging.getLogger(__name__)


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class Job(BaseModel):
    job_id: str
    title: str
    status: JobStatus = JobStatus.QUEUED
    created_at: datetime
    finished_at: datetime | None = None
    steps_done: int = 0
    steps_total: int
    cancellable: bool
    error: str | None = None


class JobControl:
    """Handed to the running work, to report progress and notice cancellation."""

    def __init__(self, job: Job, lock: threading.Lock) -> None:
        self._job = job
        self._lock = lock
        self.cancelled = threading.Event()

    def step(self) -> None:
        with self._lock:
            self._job.steps_done += 1


class JobRunner:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._jobs: dict[str, tuple[Job, JobControl]] = {}
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="job")

    def submit(
        self, title: str, steps: int, work: Callable[[JobControl], None], cancellable: bool
    ) -> Job:
        job = Job(
            job_id=secrets.token_hex(4),
            title=title,
            created_at=datetime.now(UTC),
            steps_total=steps,
            cancellable=cancellable,
        )
        control = JobControl(job, self._lock)
        with self._lock:
            self._jobs[job.job_id] = (job, control)
        self._pool.submit(self._execute, job, control, work)
        return self._snapshot(job)

    def _execute(self, job: Job, control: JobControl, work: Callable[[JobControl], None]) -> None:
        if control.cancelled.is_set():
            self._finish(job, JobStatus.CANCELLED)
            return
        with self._lock:
            job.status = JobStatus.RUNNING
        try:
            work(control)
        except RunCancelled:
            self._finish(job, JobStatus.CANCELLED)
        except Exception as exc:  # the job boundary: any failure must reach the user
            logger.exception("job %s failed", job.job_id)
            self._finish(job, JobStatus.FAILED, str(exc) or repr(exc))
        else:
            self._finish(job, JobStatus.SUCCEEDED)

    def _finish(self, job: Job, status: JobStatus, error: str | None = None) -> None:
        with self._lock:
            job.status, job.error, job.finished_at = status, error, datetime.now(UTC)

    def _snapshot(self, job: Job) -> Job:
        with self._lock:
            return job.model_copy()

    def jobs(self) -> list[Job]:
        """Return all jobs since the server started, newest first."""
        with self._lock:
            return [job.model_copy() for job, _ in reversed(self._jobs.values())]

    def cancel(self, job_id: str) -> Job | None:
        """Ask a job to stop. Trials in progress finish first, so that they clean up."""
        with self._lock:
            entry = self._jobs.get(job_id)
        if entry is None:
            return None
        job, control = entry
        if job.cancellable:
            control.cancelled.set()
        return self._snapshot(job)

    def shutdown(self) -> None:
        with self._lock:
            controls = [control for _, control in self._jobs.values()]
        for control in controls:
            control.cancelled.set()
        self._pool.shutdown(wait=True)
