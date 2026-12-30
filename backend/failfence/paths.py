"""Keeps full paths, which contain the user's name, out of reports."""

from pathlib import Path


def short_path(path: Path) -> Path:
    """Return the path relative to the current folder, or unchanged if it is outside it."""
    try:
        return path.resolve().relative_to(Path.cwd().resolve())
    except ValueError:
        return path
