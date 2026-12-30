"""Experiment history in SQLite.

Experiments never change, so each one is saved as JSON with a few columns for sorting.
Triage decisions are not in here. They live in triage.yaml, so they can be committed.
"""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from failfence.graph import ServiceGraph
from failfence.models import Experiment
from failfence.paths import short_path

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


def _key(compose_file: Path) -> str:
    return short_path(compose_file).as_posix()


class Store:
    def __init__(self, path: Path) -> None:
        self._path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.executescript(_SCHEMA)
            # Older databases do not have this column. They only had graphs of the sample app.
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
                (datetime.now(UTC).isoformat(), graph.model_dump_json(), _key(compose_file)),
            )

    def latest_graph(self, compose_file: Path) -> tuple[datetime, ServiceGraph] | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT created_at, document FROM graphs WHERE compose_file = ? "
                "ORDER BY id DESC LIMIT 1",
                (_key(compose_file),),
            ).fetchone()
        if row is None:
            return None
        return datetime.fromisoformat(row[0]), ServiceGraph.model_validate_json(row[1])
