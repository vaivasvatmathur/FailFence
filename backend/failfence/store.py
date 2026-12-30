"""Experiment history in SQLite.

Experiments are immutable, so each is stored as one JSON document next to the few
columns needed for listing. Triage decisions are not stored here: triage.yaml stays
their only source, so that they can be reviewed in version control.
"""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from failfence.graph import ServiceGraph
from failfence.models import Experiment

_SCHEMA = """
CREATE TABLE IF NOT EXISTS experiments (
    experiment_id TEXT PRIMARY KEY,
    started_at TEXT NOT NULL,
    document TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS experiments_by_time ON experiments (started_at);
CREATE TABLE IF NOT EXISTS graphs (
    id INTEGER PRIMARY KEY,
    created_at TEXT NOT NULL,
    document TEXT NOT NULL,
    compose_file TEXT NOT NULL DEFAULT 'docker-compose.yml'
);
"""


class Store:
    def __init__(self, path: Path) -> None:
        self._path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.executescript(_SCHEMA)
            # Databases from Phase 5 only had graphs of the sample application.
            columns = [row[1] for row in connection.execute("PRAGMA table_info(graphs)")]
            if "compose_file" not in columns:
                connection.execute(
                    "ALTER TABLE graphs ADD COLUMN "
                    "compose_file TEXT NOT NULL DEFAULT 'docker-compose.yml'"
                )

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        # One short-lived connection per operation keeps this safe across threads.
        connection = sqlite3.connect(self._path, timeout=10)
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def save_experiment(self, experiment: Experiment) -> bool:
        """Store an experiment. Returns False if it was already there."""
        with self._connect() as connection:
            cursor = connection.execute(
                "INSERT OR IGNORE INTO experiments VALUES (?, ?, ?)",
                (
                    experiment.experiment_id,
                    experiment.started_at.isoformat(),
                    experiment.model_dump_json(),
                ),
            )
            return cursor.rowcount == 1

    def experiment(self, experiment_id: str) -> Experiment | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT document FROM experiments WHERE experiment_id = ?", (experiment_id,)
            ).fetchone()
        return Experiment.model_validate_json(row[0]) if row else None

    def experiments(self) -> list[Experiment]:
        """Return all experiments, newest first."""
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT document FROM experiments ORDER BY started_at DESC, experiment_id"
            ).fetchall()
        return [Experiment.model_validate_json(row[0]) for row in rows]

    def save_graph(self, graph: ServiceGraph, compose_file: Path) -> None:
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO graphs (created_at, document, compose_file) VALUES (?, ?, ?)",
                (datetime.now(UTC).isoformat(), graph.model_dump_json(), compose_file.as_posix()),
            )

    def latest_graph(self, compose_file: Path) -> tuple[datetime, ServiceGraph] | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT created_at, document FROM graphs WHERE compose_file = ? "
                "ORDER BY id DESC LIMIT 1",
                (compose_file.as_posix(),),
            ).fetchone()
        if row is None:
            return None
        return datetime.fromisoformat(row[0]), ServiceGraph.model_validate_json(row[1])
